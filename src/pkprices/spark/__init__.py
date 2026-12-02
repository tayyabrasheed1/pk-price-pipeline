"""Azure Databricks lakehouse version of the pipeline: raw files -> Bronze -> Silver -> Gold (Delta Lake).

The parsing reuses pkprices.parsers, so the cloud and local pipelines apply exactly the same rules.
"""
