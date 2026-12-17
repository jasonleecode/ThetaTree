"""Local file choices shared by desktop login and the terminal check."""
from dataclasses import dataclass
import os
from pathlib import Path

from watchlist import DATABASE


KEY_NAME = "tiger_openapi_config.properties"
KEY_ENV = "TIGEROPEN_PROPS_PATH"


def file_path(value, filename):
    """A pasted directory is shorthand for the standard file inside it."""
    if not value.strip():
        return None
    try:
        path = Path(value.strip()).expanduser().absolute()
        return path / filename if path.is_dir() else path
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("路径无效，请重新选择文件。") from exc


@dataclass(frozen=True)
class AppPaths:
    key: Path | None = None
    database: Path | None = None

    @classmethod
    def load(cls, settings):
        def read(name):
            value = settings.value("paths/" + name, "", type=str)
            return Path(value) if value else None

        return cls(read("key"), read("database"))

    def save(self, settings):
        for name, path in (("key", self.key), ("database", self.database)):
            settings.setValue("paths/" + name, str(path) if path else "")
        settings.sync()
        if settings.status() != settings.Status.NoError:
            raise ValueError("无法保存路径，请检查本机配置目录的写入权限。")

    def validate_key(self):
        if self.key and (self.key.suffix.lower() != ".properties" or
                         not self.key.is_file() or not os.access(self.key, os.R_OK)):
            raise ValueError("请选择可读取的老虎 Key 配置文件（.properties）。")

    def use_key(self):
        # Both Tiger SDK clients read this process-local override at construction.
        if self.key:
            os.environ[KEY_ENV] = str(self.key)

    @property
    def data_file(self):
        return self.database or DATABASE
