import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import portfolio_feed as feed

CODE = 'TQQQ270115P00060000'
QUOTE = dict(ap=2.4, bp=2, t='2026-11-25T20:20:00.992734208Z')
GREEKS = dict(delta=-.4, gamma=.1, theta=-.02, rho=-.09, vega=.25)


def response(data):
    return io.BytesIO(json.dumps(data).encode())


class PortfolioFeedTest(unittest.TestCase):
    def test_identifiers_only_and_matching_contracts(self):
        valid = dict(symbols=['TQQQ', 'TQQQ'], contracts=[CODE, CODE])
        self.assertEqual(feed.instruments(valid), (['TQQQ'], [CODE]))
        for updates in (dict(positions=[]), dict(symbols=['TQQQ/']), dict(symbols=['QQQ']),
                      dict(contracts=['TQQQ270230P00060000']), dict(contracts=['TQQQ270115P00000000']),
                      dict(contracts=[CODE] * 101), dict(symbols=[123]), dict(contracts=[{}])):
            with self.assertRaises(ValueError):
                feed.instruments({**valid, **updates})

    def test_public_ticker_currency_time_zone_and_bad_rows(self):
        def line(key, name, price, currency='USD', stamp='2026-12-16 16:00:01'):
            fields = ['200', '名称', name + '.OQ', price] + [''] * 26 + [stamp] + [''] * 4 + [currency, '']
            return 'v_us' + key + '="' + '~'.join(fields) + '";'
        document = '\n'.join([
            line('AAPL', 'AAPL', '320.50'),
            line('XYZ', 'QQQ', '23'),
            line('HK', 'HK', '75', 'HKD'),
            line('QQQ', 'QQQ', 'NaN'),
            line('TQQQ', 'TQQQ', '45.45', stamp='bad'),
            line('SPY', 'SPY', '400', stamp='2026-07-01 16:00:00'),
        ])
        with patch.object(feed, 'urlopen', return_value=io.BytesIO(document.encode('gb18030'))) as url:
            result = feed.quotes('public', ['AAPL', 'XYZ', 'HK', 'QQQ', 'TQQQ', 'SPY'], [CODE])
        self.assertEqual(url.call_count, 1)
        self.assertEqual(result['stocks'], dict(AAPL=dict(price=320.5, time=1797454801),
                                                SPY=dict(price=400, time=1782936000)))
        self.assertTrue(result['errors'])
        self.assertEqual(result['options'], {})

    @patch.dict(os.environ, dict(APCA_API_KEY_ID='example-id', APCA_API_SECRET_KEY='placeholder'))
    def test_batch_bid_ask_iv_and_greeks(self):
        for mode, stocks, options in [('alpaca', 'sip', 'opra'), ('indicative', 'iex', 'indicative')]:
            data = dict(latestQuote=QUOTE, greeks=GREEKS, impliedVolatility=.65)
            with patch.object(feed, 'urlopen', side_effect=[
                    response(dict(quotes={'TQQQ': QUOTE})), response(dict(snapshots={CODE: data}))]) as fetch:
                reply = feed.quotes(mode, ['TQQQ'], [CODE])
            self.assertFalse(reply['errors'])
            self.assertIn('feed=' + stocks, fetch.call_args_list[0].args[0].full_url)
            self.assertIn('feed=' + options, fetch.call_args_list[1].args[0].full_url)
            self.assertIn('placeholder', dict(fetch.call_args.args[0].header_items()).values())
            self.assertNotIn('placeholder', str(reply))
            option = reply['options'][CODE]
            self.assertEqual(option['price'], 2.2)
            self.assertEqual(option['iv'], .65)
            self.assertEqual(option['greeks'], GREEKS)

    @patch.dict(os.environ, dict(APCA_API_KEY_ID='example', APCA_API_SECRET_KEY='placeholder'))
    def test_invalid_quotes_missing_greeks_and_permissions(self):
        for bad in [dict(bp=0), dict(ap=1), dict(t='bad'), dict(bp=True), dict(ap=float('inf'))]:
            with self.assertRaises(ValueError):
                feed.midpoint({**QUOTE, **bad})
        for g in [dict(delta=-.4), {**GREEKS, 'delta': .8}, {**GREEKS, 'gamma': -1}]:
            with patch.object(feed, 'urlopen', return_value=response(
                    dict(snapshots={CODE: dict(latestQuote=QUOTE, greeks=g)}))):
                self.assertNotIn('greeks', feed.alpaca([CODE], True, 'opra')[CODE])
        with patch.object(feed, 'urlopen', side_effect=[response(dict(quotes={'TQQQ': QUOTE})),
                HTTPError('url', 403, 'placeholder', {}, None)]):
            result = feed.quotes('alpaca', ['TQQQ'], [CODE])
            self.assertIn('TQQQ', result['stocks'])
            self.assertIn('权限', result['errors'][0])
            self.assertNotIn('placeholder', str(result))

    def test_missing_permissions_never_use_another_feed(self):
        with patch.dict(os.environ, clear=True), patch.object(feed, 'urlopen') as fetch:
            result = feed.quotes('alpaca', ['TQQQ'], [])
        fetch.assert_not_called()
        self.assertIn('密钥', result['errors'][0])
