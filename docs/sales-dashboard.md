# Superset による確定売上の探索（Issue #71）

## 起動・復元

Docker Compose v2 と Python 3 が必要。Flink・Superset・Trino は `compose.analytics.yaml` にまとめ、通常は一緒に起動する。既存 EC の RustFS、分析用 Iceberg REST Catalog / Trino を共有する。Superset 5.0.0 と Trino SQLAlchemy driver 0.336.0、専用 PostgreSQL 17.10 を追加する。Docker のメモリは既存構成に加えて Superset 用に 2 GiB 程度を確保する。

```sh
# 初回は .env.example を .env にコピー。既存 .env には不足する SUPERSET_* を追加
docker compose -p sample-ec-service \
  -f compose.yaml -f compose.analytics.yaml \
  up -d --build flink-jobmanager flink-taskmanager superset
```

<http://localhost:18088/superset/dashboard/confirmed-sales/> を開くと、ローカルの管理ユーザー `admin` として自動ログインする。ID・パスワードの入力は不要。チャートの作成・保存もこのユーザーで行う。Superset は loopback に限定して公開するローカル開発用の構成であり、EC 側の ZITADEL 認証はそのまま使用する。秘密鍵・メタデータ DB パスワードは `.env.example` のローカル用サンプル値を Git 管理外の `.env` に設定する。`SUPERSET_PORT` でホスト側ポートを変更できる。通常の `docker compose up -d` は既存 EC 用のままとする。

Gold の `iceberg.gold.fact_order_line` は Flink の確定売上パイプラインで作成される（[手順](flink-confirmed-sales.md)）。Superset の起動だけでは業務データや架空の売上を挿入しない。Gold 作成前でもダッシュボードの定義は復元できるが、参照時にはテーブル未作成エラーになる。

```sh
docker compose -p sample-ec-service \
  -f compose.yaml -f compose.analytics.yaml \
  run --rm superset-init  # migration と不足する初期オブジェクトの追加。既存定義は上書きしない
docker compose -p sample-ec-service \
  -f compose.yaml -f compose.analytics.yaml \
  stop superset flink-taskmanager flink-jobmanager superset-db analytics-trino analytics-rest  # 分析サービス全体を停止
```

停止後の再開時は [Flink のチェックポイント復旧手順](flink-confirmed-sales.md#再起動と復旧) に従って `RESTORE_CHECKPOINT` を指定して起動する。状態なしで Kafka を再読込すると Gold が二重計上される。

メタデータは Compose プロジェクト `sample-ec-service` の `superset-metadata` named volume に保存する。チャート・ダッシュボード・接続情報と業務 DB は別。コンテナを `docker compose -p sample-ec-service -f compose.yaml -f compose.analytics.yaml rm -sf superset superset-init superset-db` で削除しても、`up` で復元できる。`.env` と volume を両方保持すること。`down -v` は他の EC・分析 volume も削除するため、通常停止には使わない。初期オブジェクトを編集しても初期化の再実行では上書きしない。初期状態に戻したい対象のみ UI で削除してから実行する（チャートを削除した場合は初期ダッシュボードも削除して復元）。

## 接続と指標

Superset の分析接続は `trino://superset@analytics-trino:8080/iceberg/gold` のみ。SQL Lab は同期実行。Redis / Celery は不要。業務 PostgreSQL への分析接続は追加しない。専用メタデータ DB はホストへ公開しない。Superset UI は loopback のみ。

Trino の file access control で `superset` ユーザーは Gold と Iceberg の `information_schema` の SELECT に制限する。Superset 側でも DML / CTAS / CVAS を無効化する。Trino 自体は既存どおりローカル PoC の認証なし構成であり、これを外部公開のアクセス制御には使用しない。

| 指標 | 定義 |
|---|---|
| 確定売上額（円） | `SUM(net_amount)`。対象商品の明細だけを合計 |
| 販売数量 | `SUM(quantity)` |
| 確定注文数 | `COUNT(DISTINCT order_id)`。対象商品を含む確定注文の件数 |

明細は Gold の粒度を保持し、事前に商品別の注文数を足し上げない。複数商品を含む注文は全体で1件。商品別注文数の合計は全体注文数と一致するとは限らない。商品 ID は `inventory_id`。ランキングは売上額降順、最大1,000商品。

`confirmed_at` は Flink が UTC に正規化して保存したタイムゾーンなし timestamp。仮想データセットで UTC を明示して `Asia/Tokyo` に変換し、タイムゾーンなしの `confirmed_at_jst` にしてから集計する。ブラウザや Trino セッションのタイムゾーンに依存しない。日別・月別の境界はいずれも JST の 00:00。Superset 5 の標準 Trino 式は `TIMESTAMP(3)` への丸めで境界をまたぐため、日別・月別の時間粒度式を `TIMESTAMP(6)` に設定し、Gold のマイクロ秒精度を保持する。期間は開始を含み、終了を含まない。初期状態は全期間・全商品。

## フィルター・探索・SQL Lab

1. ダッシュボードの「期間（JST）」でカスタム期間（例: `2026-02-01 : 2026-03-01`）を指定する。「商品ID」で対象を選び適用する。両フィルターのスコープは5チャート全体。
2. 「日別売上推移（JST）」のメニューから Explore / チャートの探索を開く。共通指標を `sales_quantity`（販売数量）、時間粒度を Month / 月（`P1M`）に変更し実行する。
3. Save → 新規チャートとして別名保存する。Charts 一覧から再表示できる。指標 `confirmed_orders` や `inventory_id` のグループ化でも探索できる。
4. SQL Lab → SQL Editor で `Trino Gold`、catalog `iceberg`、schema `gold` を選び、次の SELECT を実行する。結果の Create chart から可視化・保存する。

```sql
SELECT inventory_id, sum(net_amount) AS sales_amount,
       sum(quantity) AS sales_quantity, count(DISTINCT order_id) AS confirmed_orders
FROM iceberg.gold.fact_order_line
GROUP BY inventory_id
ORDER BY sales_amount DESC;
```

キャッシュは無効。新規確定注文が Flink checkpoint を経て Trino から参照可能になったら、ダッシュボードのメニューの Refresh dashboard / 更新で再取得する。ページの自動更新は設定していない。

## 照合と受け入れ確認

```sh
# 全期間・全商品の実売上を照合。画面で絞った場合は SQL に同じ条件を追加
docker compose -p sample-ec-service \
  -f compose.yaml -f compose.analytics.yaml \
  exec -T analytics-trino trino --file /dev/stdin < analytics/superset/verify.sql
```

`verify.sql` の KPI・日別・月別・商品別を画面と照合する。月末 UTC `2026-01-31 14:59:59.999999` は JST 1月31日、`15:00:00` は JST 2月1日。

分析基盤の自動検証は `make test-analytics-e2e` に集約する。注文 API から在庫予約・CDC・Flink・Trino・Superset まで実接続で検証し、既存の Flink 単体テストも維持する。個別 smoke や Gold への固定 fixture の直接挿入は行わない。

UI では、共通フィルターが全5チャートで有効なこと、保存した月別数量チャートを再表示できること、新規確定注文の到着後に手動更新で増分を確認することも確認する。

## 注文 API からの一連の実動作確認

```sh
make test-analytics-e2e
```

[E2E の実行方法](analytics-e2e.md) を参照。専用 Compose project で注文を作成し、実注文 DB を期待値として Trino の全明細と Superset の売上額・販売数量・重複なし注文数・商品フィルターを照合する。追加注文後の再取得、イベント再送後の非二重計上も同じ E2E で確認する。

通常環境の `.env`・認証・既存データは使用しない。終了時に E2E 専用コンテナと volume を削除する。通常環境の UI と照合するときは `verify.sql` を使う。初期値は実売上の全期間・全商品で、画面で絞り込んだ場合は SQL にも同じ条件を追加する。

## 過去180日分のダミー売上を保存する

EC と分析基盤の起動後、リポジトリルートで実行する。

```sh
python3 scripts/seed-demo-sales-history.py
```

JST の昨日まで180日分、商品1〜5の確定注文を追加する。日ごとに件数・数量・商品構成が変わり、土日は注文が増える。単価は実行時の商品マスター価格を注文時単価として保存する。注文の `customer_id` は `historical-sales-demo-v1` とし、通常の検証注文と区別できる。

`orders`・`order_items`・`outbox_events` を同じ DB トランザクションで保存する。過去注文の投入なので、現在の在庫数は変更しない。CDC → Kafka → Flink がイベントの過去の `occurred_at` を使って Gold に反映するため、Superset の日別・月別・`Last week` の探索に使える。Flink のチェックポイント後に画面を再読み込みし、商品フィルターをクリアするか商品1〜5を選択する。

日付と日内の注文番号から安定した注文IDを生成する。同じ日に再実行すると既存の注文・明細・Outbox は追加されず、既存の価格・数量も上書きしない。後日実行すると、新しく対象になった日付分だけが追加される。業務 DB・RustFS・Catalog の既存 named volume に保存され、通常のコンテナ停止では残る。

初回投入時は業務 DB・Gold・Superset の売上額・数量・注文数を照合し、同日の再実行で追加がないことを確認する。

2026-11-29 の投入結果は、6/2〜11/28 の637注文・1,284明細、売上12,720,000円・数量2,531。業務DB・Gold・Superset APIの集計が一致し、再実行は追加0件を確認した。`Last week` は全商品で597,360円・26注文、商品ID 1・2で125,160円・17注文だった。
