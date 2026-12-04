# ドキュメントの構成

| 場所 | 内容 |
|---|---|
| このディレクトリ直下 | 利用手順、評価仕様、実装要件、セキュリティ、検証状況 |
| decisions/ | 設計判断とその理由 |
| japanese/ | 日本語評価の共有スキーマ、rubric、タグ定義 |
| development-reports/ | 開発用回答診断と人工負荷試験の集計。正式なモデル性能結果とは別 |
| ../datasets/japanese/ | 版を固定した評価問題・manifest・その版の品質検証記録 |

主な入口は[日本語評価](JAPANESE_BENCHMARK.md)、[データセット](../datasets/japanese/README.md)、[開発検証レポート](development-reports/README.md)、[実装状況](STATUS.md)です。

実際の対象モデルの回答・採点履歴、DB、重み、認証情報はこのディレクトリへ移さず、Git管理外のローカル領域に保存します。コーパスの品質記録は対象データと版を揃えるためdatasets側へ置き、同じ資料をdocsへ複製しません。
