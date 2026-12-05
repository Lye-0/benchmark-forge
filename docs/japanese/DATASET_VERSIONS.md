# 日本語会話データの版と復元

現在のファイル構造は現在のデータを表し、過去の状態はGitが管理します。公開設定や用途制限は[データセット方針](../../datasets/japanese/README.md)を維持します。

## 対応関係

| 正式コーパス | 件数 | schema / rubric | Gitタグ | タグ内の保存先 |
|---|---:|---|---|---|
| ja-pilot@0.2.0 | 100 | 1.0.0 / 1.0.0 | dataset/ja-pilot/v0.2.0 | datasets/japanese/ja-pilot/0.2.0/ |
| ja-pilot@0.3.0 | 100 | 1.1.0 / 1.1.0 | dataset/ja-pilot/v0.3.0 | datasets/japanese/ja-pilot/0.3.0/ |
| ja-expanded@0.1.0 | 1,000 | 1.2.0 / 1.2.0 | dataset/ja-expanded/v0.1.0 | datasets/japanese/ja-expanded/0.1.0/ |
| ja-conversation@0.4.0 | 1,000 | 1.2.0 / 1.2.0 | dataset/ja-conversation/v0.4.0 | datasets/japanese/ |
| ja-conversation@0.5.0（開発候補） | 5,000 | 1.2.0 / 1.2.0 | 未公開・最終検証後に作成 | datasets/japanese/ |

旧3タグは同じコミット `3412975255a3962304339ccbb33b527949bac452` を指す注釈付きタグです。そのスナップショットには3版が共存しますが、各タグが対象とする正式版は上表の通りです。旧IDを遡って改名しません。0.4.0統合版はja-expanded@0.1.0から全レコードと問題IDを継承し、コーパスID・版・manifestのパス・配布メタデータを更新しました。全20本文ファイルは移動のみでバイト列が一致します。以後はja-conversationを一貫したIDとし、将来の改善・拡張は0.5.0以降、10,000件の本番候補は品質確認後に1.0.0を検討します。件数だけで本番版と認定しません。

旧タグにschema/rubric/tag定義も含まれます。共有record/manifest JSON Schemaはschema_versionで旧版を含め検証し、rubricは1.0.0がdocs/japanese/rubrics/、1.1.0がrubrics/v2/、1.2.0がrubrics/v3/です。新統合版でも共有資材を複製しません。品質記録はdatasets、移行仕様はdocs、一般の開発・人工負荷診断はdocs/development-reportsへ置きます。

## ハッシュと既存DB

| 旧正式版 | manifestのファイルSHA-256 | 正規化manifest hash |
|---|---|---|
| ja-pilot@0.2.0 | `89722207c14f2bec2f18c40d2c416f4f78631860fb376847ddf82b273a9b9210` | `9ca9eb33e93b1492378945a17bc9c5b0daa3b6d2ea65227cf7264d5385412624` |
| ja-pilot@0.3.0 | `913457531c607a4777968a907ec41ac03ff138e99c0125eb04cd2a00e3013511` | `94ab50f62efa36d3b28ddac0fdf9cf0e96074e5d252b2aa9e2902658da15775b` |
| ja-expanded@0.1.0 | `aef0cb282094be1dfc2b755d0c892724ea0bc4dad655289e3fdc1457f4d85edd` | `36bc9b559bb0b04f3ccd12e5b6884681b6e9dd83fa8770ca2667f973096b8178` |

各旧JSONLのSHA-256・件数・バイト数はタグ内の当時のmanifestが正本です。移行前にgit archiveからmanifestと全JSONLのバイト一致を検証し、旧版を現在のツリーから除去しました。通常のコミットによる移行であり、Git履歴・既存タグの書き換えは行いません。

公開済み0.4.0統合版の正規化manifest hashは `681be5a7166e87dffb4fd917063849fab98362733d0859d380fc52e38b3e87da`。seed=20261204、count=1000、allow_unreviewed=trueの固定セットhashは新統合版で `9b6df4b4fbac08dd4030f348b160022e3571f239347aec339e78d9d3e223144f`、旧ja-expanded@0.1.0では従来の `e08b17f5ecbc2184d2a9f6d583ecbb4693e9270a9d42df8f1c1ee02411ae8abd` です。ID・manifestが違うため新旧のセットhashは区別します。

既存SQLiteの旧コーパス、問題ID、manifest hash、抽出seed、固定セットhash、schema、rubric、採点版、推論・採点履歴は変更・削除しません。現在のコーパスだけを自動準備し、同一key/hashなら既存版を再利用、同一keyでhashが異なれば拒否します。旧結果を新IDへ自動的に紐付け直しません。旧版の再現には旧設定を、新統合版の新しい評価には新IDを使います。Gitで追跡しない実行結果は、従来通り自分のDB・私有アーカイブから利用します。

## 過去版が必要な場合だけ復元する

通常はclone/pull・セットアップ・起動だけで現行版を使え、取り込み・登録操作は不要です。DBに保存済みの旧版もそのまま選べます。未保存の過去版を利用するときは、作業ブランチを変更せず、タグからリポジトリの外へ取り出します。例は改善100件です。

```sh
git fetch origin tag dataset/ja-pilot/v0.3.0
git archive --format=zip --output=../ja-pilot-v0.3.0.zip dataset/ja-pilot/v0.3.0 datasets/japanese/ja-pilot/0.3.0 docs/japanese
```

ZIPをリポジトリ外の任意フォルダーへ展開します（WindowsはExpand-Archive、Linuxはunzip等）。展開先を `/path/to/restored` とした例：

```sh
forge corpus-import /path/to/restored/datasets/japanese/ja-pilot/0.3.0
```

これは過去版を追加するときだけの既存機能です。通常利用の手順ではありません。tar形式のgit archiveも使用できます。ZIP・復元した旧データ・DBを現在の作業ツリーへ残さず、タグを付け替えずに使ってください。最新タグも `git fetch origin tag dataset/ja-conversation/v0.4.0` で明示取得できます。浅いcloneでタグがない場合は対象タグをfetchします。

## 検証範囲

回帰テストは旧3タグからのSHA-256一致・共有schema検証、新統合版の全1,000件一致、ST400/MT300/MP150ペア/RS150、既存DB保持、新旧の固定hash、空のDBでのWeb/CLI自動利用、改ざん拒否、Windows改行変換を含みます。CIでは履歴・タグを取得し、同じ検査をWindowsとLinuxで実行します。これはソフトウェアと移行の検証であり、日本語話者による人手レビュー・実モデル校正・得点の妥当性確認を意味しません。これは0.4.0時点の検証記録です。新しい9,000件の拡張は別バージョン0.5.0として進めています。


## 0.5.0開発候補の段階拡張

現在の本文は5,000件・5,750推論ケース・43パートです。0.4.0を上書きせず、新しいコーパスkey/hashとして準備します。段階的な未公開候補の修正記録と最終受入はquality/expansion-0.5.0/で管理し、既存DBの同一key/hash不一致は引き続き拒否します。開発中の候補を実利用DBへ取り込んだ場合も、その保存済み版やセットを後の候補で読み替えません。

C時点の正規化manifest hashは `354debf1f44f57bb7fd2bcdb6631a84e62ba3f9e25996d527fa96b0f052cab36`、seed=20261204・count=5000・allow_unreviewed=trueの単独固定セットhashは `5699bf48417c54384f9694353315410df3d1bb9e69c2f5b395927b46141d3e37` です。これは中間候補の実測ハッシュであり、未生成の10,000件版のハッシュではありません。最終タグは10,000件での検証とpush後のCI確認を終えてから作成します。

元の1,000件はID・順序を保持し、365件の本文を改善し635件はバイト同一です。重複のため別目的へ再著述した旧ID5件と、RS061の難度44→32の例外は品質記録に根拠と独立再読を保存しています。古いGitタグの本文・manifest・固定セットhashは変更しません。人手確認・実モデル校正は0のままです。

C通過後、ST845の暫定難度だけを独立再読で82→58へ再考しました。未公開候補の現在のmanifest hashは `1e2b752e9343f139d58f2c86dd73d671015ec8134efc4b5f28020c0f2cc598c4`、同じseed/5,000件の単独固定セットhashは `d177c085b1077e41a37a2d7061fd97c3224f5463195019381b1cabf583fb4bfb` です。上記C時点の実績とハッシュを遡って置き換えず、品質ゲートの追記に変更範囲を記録します。

ChatGPT返却レビューを取り込み、Bの固定57件を現行hashで再確認し、Bの未決34件も候補hash照合後に反映しました。提案された6件（B3件、D3件）は草稿へ適用し、私が修正版の現行hashを再読しました。B/Cを再統合した現在の未公開5,000件候補は、正規化manifest hash `dd5161775f002bbc4d172755c95a16d1faf6e429d879ee0f7337acd1498b92f9`、seed=20261204・count=5000の固定セットhash `97e882d6215117905d8221a6bcdc06697874b24e0e01b29f031fdf101d426ec6` です。B/Cの再統合後に実リポジトリコーパスで行ったソフトウェア確認では5,000論理問・5,750推論ケースを処理しました。人手レビュー・実モデル推論・Judge校正は行っていません。

返却された新規12件を含むDの著述済み244件は、243件が現行hashで採用、1件が要修正です。新規12件は私が全件読み、11件を採用、1件を類似テーマ懸念で要修正としました。Dはまだmanifest・配布用コーパスへ追加していません。10,000件完成までの未著述は4,756件です。これらのレビュー記録は公開コーパスの採用記録と混同せず、著述作業側で管理しています。

## 0.5.1：レビュー済み243件の追加

既存の5,000件にDの採用済み243件を追加した開発候補は、合計5,243件・6,028推論ケースです。ST 2,107件、MT 1,566件、MP 785件、RS 785件です。Dの要修正1件は含みません。既存DBとの版識別を保つため、コーパスkeyは `ja-conversation@0.5.1` とし、0.5.0を読み替えません。正規化manifest hashは `7310c37955bc6348226d7b27bd3e9ee22e8141ade1e9766110cb752d2a048e4c`、seed=20261204・count=5243の固定セットhashは `e76e25aed476cebef4aa178d74f31f31b5d95b66c1316cd6029efb3690016b1b` です。これは10,000件完成版ではありません。人手レビュー、実モデルによる校正は未実施です。旧記述の5,000件やD未統合の状況はこの追加前の履歴です。

## 0.5.2：修正済み1件の追加

返送された `ja-conversation-st-002055` は、目覚ましの類似題材を避ける修正を独立AIが再読して採用しました。0.5.2は計5,244件・6,029推論ケース、manifest hash `f5291388838d397d12693f6e30b16ed1c8f08147b4bb93ae782ad54ffaf47c68` です。新規250件は形式確認済みですが個別採用レビューが未完了のため、まだ含めていません。新規ST-013には入力にない返却方法を参考回答で指定する問題があり要修正です。人手レビューと実測校正は行っていません。
