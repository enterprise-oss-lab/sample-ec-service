# ローカル分析基盤 ADR

## 決定

分析基盤は `compose.analytics.yaml` overlayに分離し、既存EC ComposeのRustFS 1.0.0-rc.4を共有する。商品画像用`products`とは別に分析専用`analytics` bucketを作り、Iceberg REST catalogとTrino 483から使う。TrinoとFlinkは、同じREST Catalog (`http://analytics-rest:8181`) とwarehouse (`s3://analytics/`) を参照する。Catalogがメタデータの正本であり、エンジン固有のcatalogは持たない。

HadoopCatalog は採用しない。Trino 483 の Iceberg connector が公式に列挙する catalog は Hive metastore、Glue、JDBC、REST、Nessie、Snowflake であり、HadoopCatalog は metadata catalog としてサポート対象に含まれない。両エンジンが公式に対応する REST catalog を共通境界とした。REST fixture の背後にある SQLite catalog と RustFS を named volume へ永続化するため、catalog のテーブルポインタと Iceberg metadata/data の両方が再起動後も残る。

REST fixture は公式配布イメージ `apache/iceberg-rest-fixture:latest` を使い、digest `sha256:009f9f6897cc1e8fd6e8133c401c7a3e7c333c71293a621d06a71570ae989c29` で固定する。タグの更新によって実体が変わることはなく、自前ビルドは不要。
これは正式リリース版ではなく、2026-11-11 に main のコミット `c75374cb0e49c17eac133358776910112c153ff6` からビルドされたイメージで、JdbcCatalog の ResultSet 未解放修正（[upstream #15463](https://github.com/apache/iceberg/pull/15463)）を含む。更新時は digest を明示的に変更し、分析 E2E を実行する。
SQLite の接続数は標準の2を使い、`CATALOG_CLIENTS=1` の回避策は不要。
内部 Catalog 名は旧サーバーが固定していた `rest_backend` を維持する。新版では `catalog.name` が有効になるため、これを変えると既存 JDBC メタデータが別 Catalog として扱われる。
Flink 側の Iceberg クライアントは 1.8.1 のままとし、REST 接続の互換性は注文から Trino までの E2E で確認する。

これはローカル PoC 専用である。固定資格情報、認証なしのREST/Trino UI、単一ノードSQLite、`iceberg-rest-fixture` は本番用途ではない。分析側が追加するホスト公開ポートは `28080` (Trino)、`18181` (catalog)、`28081` (Flink)、`18088` (Superset)で、localhostだけに公開する。RustFSは既存ECの`9000/9001`を共有する。

Flink・Superset のサービス定義も `compose.analytics.yaml` に統合する。秘密鍵・DB パスワードは EC と共通の Git 管理外 `.env` に保持する。`.env.example` にローカル用サンプル値を定義し、既存 `.env` には不足する `SUPERSET_*` を追加する。

## 運用特性

- Docker には分析スタック全体で 8 GiB 以上を目安に割り当てる。
- 通常停止は `docker compose -p sample-ec-service -f compose.yaml -f compose.analytics.yaml stop superset flink-taskmanager flink-jobmanager superset-db analytics-trino analytics-rest`。共有 RustFS と named volume は残る。
- 各常駐サービスにhealthcheckがあり、`analytics` bucket作成とcatalog volumeのUID 1000への権限設定は冪等なone-shot serviceで行う。
- TrinoとFlinkで、REST Catalog URI、warehouse、ストレージendpoint、region、path-style設定および資格情報を一致させる。catalog DBとobject storageの片方だけを削除・復元してはいけない。

`bronze`と`gold` namespaceは`analytics/trino/init.sql`を実行する`analytics-namespace-init`サービスが冪等に作成する。通常の起動は `.env.example` の `SUPERSET_*` を `.env` に設定してから `docker compose -p sample-ec-service -f compose.yaml -f compose.analytics.yaml up -d --build flink-jobmanager flink-taskmanager superset`。Flink・Superset・Trino を一緒に起動する。Superset はローカル管理ユーザーに自動ログインする。個別の初期化や検証でも共通 `.env` と `compose.yaml` / `compose.analytics.yaml` を使用する。

注文から分析明細までの確認は `make test-analytics-e2e` で行う。Trino catalogにはIceberg以外を定義せず、Order／Inventory PostgreSQLへは接続しない。

Flink側の接続値は次のとおり。ジョブの詳細は [Flink 実装手順](flink-confirmed-sales.md) を参照。

| 設定 | 値 |
|---|---|
| Catalog type | `rest` |
| REST URI | `http://analytics-rest:8181` |
| Warehouse | `s3://analytics/` |
| S3 endpoint | `http://rustfs:9000` |
| Region | `us-east-1` |
| Path-style access | `true` |

## ライセンス

Apache Iceberg、Trino は Apache License 2.0、RustFSはApache License 2.0。ここではローカル実行用コンテナを変更せず利用する。

## 参照仕様

- Trino 483 Iceberg connector: <https://trino.io/docs/483/connector/iceberg.html>
- Trino 483 Iceberg REST catalog: <https://trino.io/docs/483/object-storage/metastores.html#rest-catalog>
- Apache Iceberg REST catalog: <https://iceberg.apache.org/docs/1.12.0/rest-catalog-spec/>
