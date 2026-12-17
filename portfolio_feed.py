"""Read-only US quotes. The client sends instrument identifiers only."""
import json
import math
import os
import re
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo('America/New_York')
TICKER = re.compile(r'[A-Z][A-Z0-9.-]{0,14}')
OPTION = re.compile(r'([A-Z]{1,6})(\d{6})[CP](\d{8})')
GREEKS = ('delta', 'gamma', 'theta', 'vega', 'rho')


def instruments(payload):
    if not isinstance(payload, dict) or set(payload) != {'symbols', 'contracts'}:
        raise ValueError
    symbols, contracts = payload['symbols'], payload['contracts']
    if not (isinstance(symbols, list) and 1 <= len(symbols) <= 100 and
            isinstance(contracts, list) and len(contracts) <= 100):
        raise ValueError
    if not all(isinstance(s, str) and TICKER.fullmatch(s) for s in symbols):
        raise ValueError
    for code in contracts:
        match = isinstance(code, str) and OPTION.fullmatch(code)
        if not match or match[1] not in symbols or not int(match[3]):
            raise ValueError
        datetime.strptime('20' + match[2], '%Y%m%d')
    return sorted(set(symbols)), sorted(set(contracts))


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def public_prices(symbols):
    url = 'https://qt.gtimg.cn/q=' + ','.join('us' + ticker for ticker in symbols)
    with urlopen(url, timeout=8) as response:
        text = response.read().decode('gb18030', errors='replace')
    prices = {}
    for line in text.splitlines():
        key, _, raw = line.partition('="')
        ticker = key.removeprefix('v_us')
        fields = raw.split('~')
        if (ticker not in symbols or len(fields) < 36 or fields[35] != 'USD'
                or fields[2].rsplit('.', 1)[0] != ticker):
            continue
        try:
            price = float(fields[3])
            stamp = datetime.strptime(fields[30], '%Y-%m-%d %H:%M:%S').replace(tzinfo=NEW_YORK)
            if positive(price):
                prices[ticker] = dict(price=price, time=int(stamp.timestamp()))
        except ValueError:
            continue
    return prices


def midpoint(quote):
    bid, ask = quote['bp'], quote['ap']
    if not positive(bid) or not positive(ask) or ask < bid:
        raise ValueError
    stamp = datetime.fromisoformat(quote['t'].replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError
    return dict(price=(bid + ask) / 2, bid=bid, ask=ask, time=int(stamp.timestamp()))


def alpaca(symbols, options, feed):
    path = '/v1beta1/options/snapshots' if options else '/v2/stocks/quotes/latest'
    params = urlencode(dict(symbols=','.join(symbols), feed=feed))
    request = Request('https://data.alpaca.markets' + path + '?' + params)
    for key in ('APCA-API-KEY-ID', 'APCA-API-SECRET-KEY'):
        request.add_unredirected_header(key, os.environ[key.replace('-', '_')])
    with urlopen(request, timeout=6) as response:
        data = json.load(response)['snapshots' if options else 'quotes']
    results = {}
    for symbol in symbols:
        try:
            item = data[symbol]
            row = midpoint(item['latestQuote'] if options else item)
            if options:
                if positive(item.get('impliedVolatility')):
                    row['iv'] = item['impliedVolatility']
                g = item.get('greeks')
                if (isinstance(g, dict) and all(type(g.get(k)) in (int, float)
                        and math.isfinite(g[k]) for k in GREEKS)
                        and 0 <= g['delta'] * (1 if symbol[-9] == 'C' else -1) <= 1
                        and g['gamma'] >= 0 and g['vega'] >= 0):
                    row['greeks'] = {k: g[k] for k in GREEKS}
            results[symbol] = row
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            continue
    return results


def quotes(feed, symbols, contracts):
    result = dict(feed=feed, stocks={}, options={}, errors=[])
    if feed != 'public' and not all(os.environ.get(k) for k in ('APCA_API_KEY_ID', 'APCA_API_SECRET_KEY')):
        result['errors'].append('服务端缺少 Alpaca 行情密钥')
        return result
    for options, codes in ((False, symbols), (True, contracts)):
        if not codes or (options and feed == 'public'):
            continue
        label = '期权' if options else '标的'
        try:
            if feed == 'public':
                rows = public_prices(codes)
            else:
                feeds = ('sip', 'opra') if feed == 'alpaca' else ('iex', 'indicative')
                rows = alpaca(codes, options, feeds[options])
            result['options' if options else 'stocks'] = rows
            missing = [s for s in codes if s not in rows]
            if missing:
                result['errors'].append(label + '无有效报价 ' + ', '.join(missing[:5]))
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            code = getattr(exc, 'code', None)
            detail = {401: '请检查密钥', 403: '请检查行情权限', 429: '请求过于频繁'}.get(code, '行情源连接或响应异常')
            result['errors'].append(label + ' · ' + detail)
    return result
