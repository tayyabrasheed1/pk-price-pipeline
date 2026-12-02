"""The Databricks job gets the storage key from an env var and sets the account-specific Spark conf.

(Bundles do not substitute ${var.*} inside spark_conf keys, so the key cannot be set there.)
"""
from pkprices.spark.storage import STORAGE_KEY_ENV, configure_storage_key


class FakeConf:
    def __init__(self):
        self.values = {}

    def set(self, key, value):
        self.values[key] = value


class FakeSpark:
    def __init__(self):
        self.conf = FakeConf()


def test_sets_account_key_from_env(monkeypatch):
    monkeypatch.setenv(STORAGE_KEY_ENV, "c2VjcmV0\n")
    spark = FakeSpark()
    assert configure_storage_key(spark, "pkpricesabc") is True
    assert spark.conf.values == {"fs.azure.account.key.pkpricesabc.dfs.core.windows.net": "c2VjcmV0"}


def test_no_env_leaves_conf_alone(monkeypatch):
    monkeypatch.delenv(STORAGE_KEY_ENV, raising=False)
    spark = FakeSpark()
    assert configure_storage_key(spark, "pkpricesabc") is False
    assert spark.conf.values == {}
