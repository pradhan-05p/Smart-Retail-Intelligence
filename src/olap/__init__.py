"""
OLAP subsystem: canonical cube state, pure operations, SQL compiler and engine.

* ``hierarchy``  dimension hierarchies, member keys/IDs, allowlisted SQL fragments
* ``state``      the canonical, validated ``OlapState``
* ``operations`` deterministic transitions ``state -> state``
* ``sql``        parameterised statement builders (ROLLUP, CUBE, GROUPING SETS)
* ``engine``     execution against the dataset's read-only DuckDB warehouse and
                 assembly of the documented view contract
"""
