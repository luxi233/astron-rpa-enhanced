import json
import pathlib

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.actionlib.locale import apply_locale, load_locale
from astronverse.actionlib.tree import treeMg
from astronverse.baseline.config.config import load_config
from astronverse.database.database import Database
from astronverse.database.hana_ext import Hana
from astronverse.database.mysql_ext import MySQL
from astronverse.database.oracle import Oracle
from astronverse.database.postgresql import PostgreSQL
from astronverse.database.redis_ext import Redis
from astronverse.database.sql_builder_ext import SqlBuilderExt
from astronverse.database.sqlite3_ext import SQLite3
from astronverse.database.sqlserver_ext import SQLServer

LANGS = ("zh_CN", "en_US")

if __name__ == "__main__":
    version = load_config("pyproject.toml")["project"]["version"]
    config.set_config_file("config.yaml")
    atomicMg.register(Database, version=version)
    atomicMg.register(Hana, version=version)
    atomicMg.register(MySQL, version=version)
    atomicMg.register(Oracle, version=version)
    atomicMg.register(PostgreSQL, version=version)
    atomicMg.register(Redis, version=version)
    atomicMg.register(SQLite3, version=version)
    atomicMg.register(SQLServer, version=version)
    atomicMg.register(SqlBuilderExt, version=version)
    atomicMg.meta()

    base_meta: dict = json.loads(pathlib.Path("meta.json").read_text(encoding="utf-8"))
    for lang in LANGS:
        locale = load_locale(lang)
        out_dir = pathlib.Path("resources") / lang
        out_dir.mkdir(parents=True, exist_ok=True)

        # meta.json
        meta_path = out_dir / "meta.json"
        meta_path.write_text(
            json.dumps(apply_locale(base_meta, locale), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        treeMg.root_nodes = {}
        treeMg.load_default_node_config(locale=lang)
        treeMg.build_from_meta_and_config(str(meta_path), "config.yaml")
        tree_path = out_dir / "tree.json"
        treeMg.meta(str(tree_path))
