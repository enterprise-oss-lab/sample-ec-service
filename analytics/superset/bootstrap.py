"""Restore missing seed objects; never overwrite analysts' saved work (Superset 5.0)."""

import json
import secrets

from superset.app import create_app

SALES_SQL = """SELECT order_id, order_item_id, inventory_id, quantity, net_amount,
    CAST(at_timezone(with_timezone(confirmed_at, 'UTC'), 'Asia/Tokyo')
         AS timestamp(6)) AS confirmed_at_jst
FROM iceberg.gold.fact_order_line"""


def restore():
    from superset.connectors.sqla.models import SqlaTable, SqlMetric, TableColumn
    from superset.extensions import db, security_manager
    from superset.models.core import Database
    from superset.models.dashboard import Dashboard
    from superset.models.slice import Slice

    admin = security_manager.find_user(username="admin")
    if admin is None:
        admin = security_manager.add_user(
            username="admin",
            first_name="Local",
            last_name="Analyst",
            email="admin@example.test",
            role=security_manager.find_role("Admin"),
            password=secrets.token_urlsafe(32),
        )
        if not admin:
            raise RuntimeError("Could not create local admin")

    database = (
        db.session.query(Database).filter_by(database_name="Trino Gold").one_or_none()
    )
    if database is None:
        database = Database(
            database_name="Trino Gold",
            sqlalchemy_uri="trino://superset@analytics-trino:8080/iceberg/gold",
            expose_in_sqllab=True,
            allow_dml=False,
            allow_ctas=False,
            allow_cvas=False,
            allow_run_async=False,
            cache_timeout=-1,
        )
        db.session.add(database)
        db.session.flush()

    dataset = (
        db.session.query(SqlaTable)
        .filter_by(
            database_id=database.id,
            table_name="確定売上明細（JST）",
        )
        .one_or_none()
    )
    if dataset is None:
        dataset = SqlaTable(
            table_name="確定売上明細（JST）",
            database=database,
            schema="gold",
            sql=SALES_SQL,
            main_dttm_col="confirmed_at_jst",
            cache_timeout=-1,
            owners=[admin],
        )
        dataset.columns = [
            TableColumn(
                column_name=name,
                type=kind,
                is_dttm=name == "confirmed_at_jst",
                groupby=True,
                filterable=True,
            )
            for name, kind in [
                ("order_id", "VARCHAR"),
                ("order_item_id", "BIGINT"),
                ("inventory_id", "BIGINT"),
                ("quantity", "BIGINT"),
                ("net_amount", "BIGINT"),
                ("confirmed_at_jst", "TIMESTAMP"),
            ]
        ]
        dataset.metrics = [
            SqlMetric(
                metric_name=name,
                verbose_name=label,
                expression=expression,
                d3format=number_format,
                description=description,
            )
            for name, label, expression, number_format, description in [
                (
                    "sales_amount",
                    "確定売上額（円）",
                    "SUM(net_amount)",
                    ",.0f",
                    "確定した明細の売上額",
                ),
                (
                    "sales_quantity",
                    "販売数量",
                    "SUM(quantity)",
                    ",.0f",
                    "対象明細の数量合計",
                ),
                (
                    "confirmed_orders",
                    "確定注文数",
                    "COUNT(DISTINCT order_id)",
                    ",.0f",
                    "対象商品を含む確定注文の重複なし件数。商品別件数の合計は全体件数と一致しない",
                ),
            ]
        ]
        db.session.add(dataset)
        db.session.flush()

    charts = []
    specs = [
        ("確定売上額（円）", "big_number_total", {"metric": "sales_amount"}),
        ("販売数量", "big_number_total", {"metric": "sales_quantity"}),
        ("確定注文数", "big_number_total", {"metric": "confirmed_orders"}),
        (
            "日別売上推移（JST）",
            "echarts_timeseries_line",
            {
                "metrics": ["sales_amount"],
                "groupby": [],
                "x_axis": "confirmed_at_jst",
                "time_grain_sqla": "P1D",
                "markerEnabled": True,
                "order_desc": False,
            },
        ),
        (
            "商品別売上ランキング",
            "table",
            {
                "metrics": ["sales_amount", "sales_quantity", "confirmed_orders"],
                "groupby": ["inventory_id"],
                "query_mode": "aggregate",
                "order_desc": True,
                "timeseries_limit_metric": "sales_amount",
                "row_limit": 1000,
                "include_time": False,
            },
        ),
    ]
    for title, viz_type, options in specs:
        chart = (
            db.session.query(Slice)
            .filter_by(
                slice_name=title,
                datasource_id=dataset.id,
                datasource_type="table",
            )
            .one_or_none()
        )
        if chart is None:
            params = {
                "datasource": f"{dataset.id}__table",
                "viz_type": viz_type,
                "granularity_sqla": "confirmed_at_jst",
                "time_range": "No filter",
                "adhoc_filters": [],
                "row_limit": 10000,
                "y_axis_format": ",.0f",
                **options,
            }
            chart = Slice(
                slice_name=title,
                viz_type=viz_type,
                datasource_id=dataset.id,
                datasource_type="table",
                params=json.dumps(params),
                owners=[admin],
                cache_timeout=-1,
            )
            db.session.add(chart)
            db.session.flush()
        charts.append(chart)

    dashboard = (
        db.session.query(Dashboard).filter_by(slug="confirmed-sales").one_or_none()
    )
    if dashboard is None:
        position = {
            "DASHBOARD_VERSION_KEY": "v2",
            "ROOT_ID": {"id": "ROOT_ID", "type": "ROOT", "children": ["GRID_ID"]},
            "GRID_ID": {
                "id": "GRID_ID",
                "type": "GRID",
                "children": ["ROW-KPI", "ROW-CHARTS"],
                "parents": ["ROOT_ID"],
            },
        }
        for row_id, row_charts, width, height in [
            ("ROW-KPI", charts[:3], 4, 18),
            ("ROW-CHARTS", charts[3:], 6, 50),
        ]:
            position[row_id] = {
                "id": row_id,
                "type": "ROW",
                "children": [],
                "parents": ["ROOT_ID", "GRID_ID"],
                "meta": {"background": "BACKGROUND_TRANSPARENT"},
            }
            for chart in row_charts:
                key = f"CHART-{chart.id}"
                position[row_id]["children"].append(key)
                position[key] = {
                    "id": key,
                    "type": "CHART",
                    "children": [],
                    "parents": ["ROOT_ID", "GRID_ID", row_id],
                    "meta": {
                        "chartId": chart.id,
                        "width": width,
                        "height": height,
                        "sliceName": chart.slice_name,
                    },
                }
        scope = {"rootPath": ["ROOT_ID"], "excluded": []}
        filters = [
            {
                "id": "NATIVE_FILTER-time",
                "type": "NATIVE_FILTER",
                "name": "期間（JST）",
                "filterType": "filter_time",
                "targets": [{}],
                "defaultDataMask": {"extraFormData": {}, "filterState": {}},
                "controlValues": {},
                "cascadeParentIds": [],
                "scope": scope,
            },
            {
                "id": "NATIVE_FILTER-product",
                "type": "NATIVE_FILTER",
                "name": "商品ID",
                "filterType": "filter_select",
                "targets": [
                    {"datasetId": dataset.id, "column": {"name": "inventory_id"}}
                ],
                "defaultDataMask": {"extraFormData": {}, "filterState": {}},
                "controlValues": {
                    "multiSelect": True,
                    "enableEmptyFilter": False,
                    "searchAllOptions": True,
                    "inverseSelection": False,
                },
                "cascadeParentIds": [],
                "scope": scope,
            },
        ]
        dashboard = Dashboard(
            dashboard_title="確定売上分析（JST）",
            slug="confirmed-sales",
            published=True,
            owners=[admin],
            slices=charts,
            position_json=json.dumps(position),
            json_metadata=json.dumps(
                {
                    "native_filter_configuration": filters,
                    "refresh_frequency": 0,
                    "timed_refresh_immune_slices": [],
                    "cross_filters_enabled": False,
                }
            ),
        )
        db.session.add(dashboard)
    db.session.commit()
    print("Restored missing seed objects: /superset/dashboard/confirmed-sales/")


if __name__ == "__main__":
    with create_app().app_context():
        restore()
