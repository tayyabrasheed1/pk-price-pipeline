"""Give Spark the ADLS account key for the job's storage account.

The Databricks job passes the key from the secret scope as an environment variable
(spark_env_vars in databricks.yml). It is set here because Asset Bundles do not substitute
${var.storage_account} inside spark_conf *keys*, so `fs.azure.account.key.<account>...`
cannot be written in the bundle. No pyspark import, so this is testable anywhere.
"""
from __future__ import annotations

import os

STORAGE_KEY_ENV = "PKPRICES_STORAGE_KEY"


def configure_storage_key(spark, storage_account: str) -> bool:
    """Set the account-key conf from $PKPRICES_STORAGE_KEY. Returns False if the variable is unset."""
    key = os.environ.get(STORAGE_KEY_ENV, "").strip()
    if not key:
        return False
    spark.conf.set(f"fs.azure.account.key.{storage_account}.dfs.core.windows.net", key)
    return True
