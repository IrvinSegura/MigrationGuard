"""Dynamic verification: run a migration against a throwaway PostgreSQL under load.

``probe`` starts PostgreSQL in a container, applies the earlier migrations, fills the tables
the new migration locks, runs SELECT and INSERT clients against them and samples
``pg_stat_activity`` while the migration runs, to measure how long the traffic was blocked.
It never connects to an existing database: the migration really runs.
"""
