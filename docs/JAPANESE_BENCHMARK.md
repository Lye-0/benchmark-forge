# 日本語会話評価 / Japanese Preview v1

日本語の自然な自由回答を評価する独立モードです。既存の数学・論理・プログラミング等の生成器、採点版、保存済みセットのハッシュは維持します。コーパス・回答・採点情報は評価と研究だけに使用し、学習、Fine-tuning、蒸留、強化学習、学習データ選別には転用しません。正式コーパス本体と品質記録は`datasets/japanese/`でGit管理します。回答・採点ログはGit管理外です。

## 実装判断と既存実装との整合

基準は `bf610df915e8ee933a4bd35a5f1861d763d1e821`。着手時のorigin/mainと一致しました。Python/FastAPI/Typer、SQLiteのsets/set_items/results/attempts、React/Vite、Ollamaのストリーム処理、ローカルTransformersワーカー、holdout、アーカイブ・回帰テスト・Windows起動とCIの構成を確認しました。

- 既存のProblem/AnswerSpec/Grade/Resultを置換せず、`features.japanese`に評価レコード、logical_id、case_idを保存します。専用の外部スキーマをAdapterで内部表現へ接続します。
- `PublicProblem`は日本語評価だけrole付きmessagesを持ち、従来はpromptとproblem_idの2項目だけをシリアライズします。`Problem.public()`はinputからだけ構築し、metadata/evaluation/provenanceは推論境界を越えません。
- `SetConfig.count`は内部推論ケース数。従来評価は最大8,000のまま、日本語だけ11,500まで。外部JapaneseConfigは論理問題最大10,000。MPは1ペア1件、A/Bを連続した独立ケースに展開し、再試行は失敗したケースのみです。
- DB v4は日本語コーパス、索引付き問題、追記専用採点履歴を追加します。既存のセットや結果を再生成しません。旧アプリはv4を開けません。更新前に停止してデータ領域をバックアップしてください。
- CLI/Webは同じImporter、sampling、Scheduler、採点・集計を使用します。日本語に通常評価の総合正答率を流用せずN/Aとし、4形式の指標を別に表示します。任意の合成指標は初版では実装しません。

## 固定データ契約

公開可能な契約は[japanese/schemas](japanese/schemas)、カテゴリは[japanese/registry.json](japanese/registry.json)、採点軸・アンカーは[japanese/rubrics](japanese/rubrics)です。型の正本は`japanese_schema.py`。JSON Schemaに加え、Pythonでrole交互順序、参照ID、カテゴリと小カテゴリ、正解の1点、選択肢の重複などの相互条件を検証します。未登録カテゴリを自動追加しません。旧スキーマ/rubric版1.0.0とID末尾v1を維持し、改善版はスキーマ/rubric版1.1.0とID末尾v2を使用します。v2の基準はrubrics/v2に独立保存します。

- ST: user発言1件。公開contextを先頭発言へ`状況: ...`として付加できます。
- MT: user/assistant交互、userで終了。3〜101発言、`history_mode=fixed`のみ。過去のassistant発言は対象モデルが生成したものではありません。
- MP: case_idをa/b順で2件。各ケースの公開入力を別々に送信します。自由回答の意味判定は人間/任意のjudge、公開入力に示した有限ラベルだけはルール採点可能です。
- RS: 4択。内部option IDをseedでシャッフルし、表示番号1〜4と対応表をfreeze。番号単体と全角数字、前後空白、単一の丸括弧のみ正規化します。説明付きや複数番号は無効です。
- target_difficultyは0〜100の連続値、empirical_difficultyは未校正なのでnull。帯は[0,20)、[20,40)、[40,60)、[60,80)、[80,100]。帯に丸めて値を置換しません。
- 文字列は空白だけを拒否、1発言最大20,000文字、会話合計150,000文字、1行1MB。JSONの重複キー、非有限値、未知キー・型の誤りを拒否します。
- provenanceは作成者、source_type、モデル名（不明な識別情報は不明と記録）、batch_id、利用条件、検証状態を必須管理。human_reviewedには評価者と確認記録を必須とします。フラグの存在だけで検証の真実性を保証するものではありません。

## インポートとデータ管理

コーパスはUTF-8のmanifest.jsonとJSONLパートで構成します。manifestの`format=forge-japanese-corpus-v1`、purpose=evaluation_only、visibility=privateまたはpublic、language=ja、corpus_id、version、schema_version、rubric_version、source、validation_status、filesが必須です。filesにはpath、type、count、sha256、bytesを記載します。各形式を複数パートに分けられ、順番はmanifestのfiles順と各ファイルの行順です。最大100パート、合計10,000件・1GB。manifest自体は100KBまで。

URL取得、コード実行、ZIP展開をImporterで行いません。パストラバーサル、絶対パス、Windowsのドライブ/UNC形式、シンボリックリンクを拒否します。CLIは利用者が指定したローカルパスだけを読み、Webの通常画面は同梱の現行版を自動利用し、追加コーパスは既存CLIまたはinbox APIから取り込めます。巨大データをHTTPの1文字列として送信しません。インポート全体は単一トランザクションで、エラーは私有本文を出さずロールバックします。同じ版の変更は拒否し、同じデータの再取り込みは冪等です。

完全重複は外部IDとNFKC・空白正規化した公開入力で拒否します。近似重複は公開本文の文字5-gram/bottom-64 sketch、Jaccard 0.7以上の候補抽出です。索引の候補数には上限があり、意味重複や人名置換の完全検出ではありません。近似候補数ゼロでも自然さ・多様性を保証しません。

現行コーパスは`datasets/japanese/manifest.json`から直接認識し、宣言された本文だけをGit管理します。旧版は[Gitタグから復元](japanese/DATASET_VERSIONS.md)します。共有スキーマ・rubric・タグ定義は`docs/japanese/`を参照します。品質記録は現行コーパスのquality/に置き、実行・採点ログやDBは含めません。secret_scanはmanifestにない実コーパスと、場所を問わず機密・実行ログを拒否します。`.benchmark-forge/`等のローカル領域は引き続き除外します。旧版の非公開表記は当時の記録として保持し、現在の配布方針は[共通方針](../datasets/japanese/README.md)を参照してください。

## 抽出・実行

互換用の単独API/CLIで利用する件数プロファイルは100/500/1,000/3,000/5,000/10,000とCustom。初回本番目標はST 4,000、MT 3,000、MP 1,500ペア、RS 1,500。カテゴリごとの計画配分はregistryのtarget_allocationに版管理します。

通常は選択形式の40/30/15/15を正規化して最大剰余法で整数化（同率はID辞書順）。形式内は利用可能なカテゴリ×難易度帯の件数に比例して最大剰余法で層化します。選択した全フィルター対象を全件実行する場合はその全件分布を保持します。指定形式不足・指定カテゴリの空層は拒否し、他形式やカテゴリで置換しません。未指定の空層は補完せず、実際の割当をセットmetadataへ保存します。

既定はhuman_reviewedのみ。未確認試作を使うときだけ`allow_unreviewed=true`を明示します。同一コーパス版、設定、seed、rubric版は同じ問題順・選択肢順・ハッシュです。freezeはモデル選択と独立し、同一セットを複数モデルに再利用できます。実行時のモデルsnapshotを別途保存します。

```sh
uv run forge corpus-import /absolute/private/corpus/manifest.json
uv run forge corpus-list
uv run forge japanese-set /absolute/private/config.json
uv run forge run SET_ID --models local-model-a,local-model-b
uv run forge resume RUN_ID --retry
```

config.json例:

```json
{"corpus_key":"my-corpus@1.0.0","count":100,"seed":42,"types":["single_turn","multi_turn","minimal_pair","response_selection"],"categories":[],"difficulty_min":0,"difficulty_max":100,"allow_unreviewed":false}
```

既存の`model-register`で登録済みのローカルOllama/Transformersを使用します。Mockは診断のみ。Codex liveを日本語評価へ新たに接続しません。Transformersはローカルchat_templateがなければ失敗し、履歴を1発言に潰したり黙って切り詰めたりしません。

Webは通常どおり`npm --prefix apps/web run build`、`uv run forge serve`（既定127.0.0.1:8000）で起動し、「日本語会話評価」を開きます。Windowsも既存PowerShell手順で起動できます。Windows実機確認は別途必要です。

## 採点と指標

ST/MTを参考回答との完全一致で採点しません。推論保存後にpendingとし、既存Result上のungradableはこのモードでは「未採点の推論完了」を表します。timeout/error/emptyと採点器failedは別です。

- ST/MT: 事前定義の適用軸を0〜4で採点し、均等平均を4で割り0〜1にします。旧1.0.0はN/A=nullを分母から除き、全軸N/Aを拒否。新1.1.0は問題作成時に適用軸を明示し、全選定軸の整数採点が必須でnull/N/Aを拒否します。判定できない場合は採点待ち・失敗として残します。候補回答を見て適用軸や重みを変更しません。
- MP: A/Bの両方が正解したペアの割合。ケース部分点は0/0.5/1、A/Bそれぞれの内訳も保存します。
- RS: 厳格正答率と事前定義部分点を別に集計。すべての正解は1点、無効回答は0。部分点未校正を明示します。
- 全割当、推論済み、採点済み、採点率、状態別件数を表示。採点済み品質平均にはcoverageを併記。未採点/採点器障害を0点にせず全割当指標はN/A。対象モデルの推論失敗は完了後の全割当指標で0点とし、品質平均には混ぜません。
- 再試行はresultsの現在値だけを集計し、推論attempts・採点試行は別に保持。再採点は保存済み回答に対して行います。

```sh
uv run forge japanese-judge RUN_ID local-judge-model judge-v1
uv run forge japanese-score RUN_ID 0 /absolute/private/human-score.json
uv run forge japanese-report RUN_ID --edition human-v1 --output /absolute/private/report.json
```

人手採点の入力例（実際には問題に定義された全適用軸が必要）:

```json
{"edition":"human-v1","evaluator":"reviewer-id","judgment":{"axis_scores":{"naturalness":4,"intent":3},"correct":null,"reason":"文脈に合うが意図の把握に軽微な不足","flags":[]}}
```

MPの人手採点はaxis_scores={}、correctを真偽にします。RSは固定ルール採点です。`rule`は予約版IDです。同じ採点版の評価者・モデル条件変更は拒否し、新しい版IDを要求します。訂正は追記し、最新の試行だけを集計します。

任意のjudgeはローカルOllama/Transformersのみ。対象と同一のモデル設定での自己採点を拒否します。別名・別サーバーで同じ重みを使うことの完全な自動検出はできません。モデル名・revision・量子化・推論設定、rubric版、採点指示とアンカーのハッシュ、生出力、構造化結果、失敗と処理時間を保存します。rubric・期待条件・候補回答を信頼できないデータとして区切って渡し、JSON出力を厳密検証します。judgeにはツールを渡しません。プロンプトインジェクションへの指示と型検証で意味的な採点の堅牢性を保証するものではありません。

judgeはケース単位で永続化する逐次処理。失敗・中断後に同じコマンド/版で再開すると採点済みをスキップします。Webでは要求が完了するまで待機します。専用のバックグラウンド採点ジョブキュー・中止UIは未実装です。採点時間を対象モデルの推論レイテンシに加算しません。

比較画面で日本語の採点版を指定できます。同一freeze・同一採点版と条件ハッシュを確認し、Mock・未完了は警告します。正式Standardや客観的能力との合算は行いません。

## 私有アーカイブと復元

```sh
uv run forge archive RUN_ID /absolute/private/run.jsonl
uv run forge japanese-restore /absolute/private/run.jsonl
```

既存のJSONL/CSV/Markdownと分割・gzip出力を維持。アーカイブには全固定問題、回答、推論試行、全採点版の生出力・試行を含みます。復元は全体トランザクションで、問題・ケースのハッシュ、対応、件数、セットハッシュを検証。既存ランを上書きしません。稼働状態はpausedとして復元します。復元後はコーパスの元ディレクトリがなくてもfreezeから再開可能です。元のCorpus Storeの索引を復元する機能ではありません。単一JSONL/gzipの復元に対応し、分割アーカイブからの直接復元は未実装です。

## データ作成・採用の境界

現在は[作成ガイド](japanese/AUTHORING_GUIDE.md)に従い、公開済みja-conversation@0.4.0の1,000件を監査し、別バージョン0.5.0へ9,000件を追加する工程です。作業ツリーの現行本文は5,000件で、2,000件・5,000件の内部品質ゲートを通過しました。10,000件を完成済みとは扱いません。実際の件数・本文ハッシュはmanifest、現在の採用ハッシュはquality/expansion-0.5.0/のレビュー索引が正本です。

問題は評価前に個別著述し、作成担当と別のAIが全公開入力・参考回答・条件・タグ・難易度根拠を読み、指摘修正後も現行ハッシュで再読します。名前・数値・語尾だけを交換した増量、隠れた必須条件、自然な別解の不当減点は認めません。完全一致・近似候補・形式をまたぐ意味的な重複を点検しますが、自動検査やAIレビューで全意味重複の不存在を証明できません。

人手レビュー0、実測難易度・部分点・実モデルJudgeの校正0という制限は維持します。以前の試作100件で人手確認を先行条件とした工程は、今回ユーザーが明示的に許可した段階的な独立AIレビュー工程へ更新されています。人手未確認を検証済み本番品質に読み替えず、件数だけで1.0.0へ昇格させません。

提供元の適用規約と公開による汚染の記録は[配布方針](../datasets/japanese/README.md)を参照してください。架空の評価問題をこのCodex作業内で著述し、実在の私有会話や個人の連絡先は収集しません。外部生成API・課金契約・ブラウザーによる出力取得を自動開始する機能はありません。

## 検証と残項目

`uv run python scripts/profile_japanese.py`は人工データ1,000/10,000件で取り込み、freeze、1,150/11,500ケース、保存、全ページ取得、アーカイブ、別DB復元を検証します。MTには約2,000字の人工履歴を含めます。結果は[人工負荷レポート](development-reports/2026-12-04-japanese-load.json)。推論は実行せず人工結果を保存する試験で、実モデルの性能・推論時間・採点品質や自然なコーパスの多様性を証明しません。

実際の同梱5,000件で自動取り込み、固定、Web/CLI、Mock5,750回、全件取得、集計、SQLite、アーカイブ復元を検証しました。[段階別検証](development-reports/2026-12-05-japanese-expansion-stages.json)に実績を記録します。10,000件の実データ検証、実モデル（小/中/大）、GPU、Windows実機、人手採点とjudgeの一致率、長期耐久は未完了です。Mockはソフトウェア検証であり、会話品質や採点の妥当性を実証しません。動的MT、合成スコア、意味的重複の完全検出、採点者間一致の自動分析は未実装です。


## 改善版 ja-pilot@0.3.0の履歴

以下は0.3.0時点の記録です。現在の著述工程・配布方法は上記の作成ガイドと同梱方針を参照してください。

[作成・レビューガイド](JAPANESE_DATASET_GUIDE.md)に従い、旧版100件を全件改善しました。ST/MT/MP/RSは各25件を維持。全件の意味あるタグ・暫定難易度・参考回答・評価条件を見直し、ST/MTは問題ごと3〜6軸を選定。全50件に複数の許容回答例を用意しました。

MTの履歴長は3発言5件、5〜7発言9件、9〜15発言7件、17〜31発言3件、33以上1件（最大35）。MPは意味変化18/維持7で、変更・維持条件を個別記述。RSの100候補は0/0.25/0.5/0.75/1点が6/17/27/22/28個、意図的複数正解3件、最高点の内部IDはa/b/c/d各7個です。部分点は未校正です。

作成に参加しないAIが全100件を読み、指摘を修正・再レビューしました。最終AI判定は採用推奨100、未解決0。これは試作としてのAI判定であり、人手確認0、実測校正0、本番品質認定なしです。完全重複0、近似重複の自動候補0でも、意味的重複や回答スタイルへの偏りがないと保証しません。旧0.2.0を保持し、量産を開始しません。

新しい`forge corpus-quality CORPUS_KEY OUTPUT`は取り込み済みコーパスの分布、MT長、RSの点数・ID・位置・長さ、軸・参考回答数、重複候補を私有JSONへ保存します。本文を公開用レポートへ出力しません。v2の数値設定はfreeze前に正規化し、省略した既定値と明示した同値設定、保存設定の再読込で同じハッシュになります。旧v1の既存ハッシュ・計算経路は維持します。

配布ZIPには全100件、manifest、schema、rubric、各件の最終レビュー・修正前の履歴、レビュー時点と配布時点のhash対応、各分布、変更点、未検証事項、テスト結果を同梱します。実モデルの識別力・採点者間一致・人手による自然さ確認は引き続き未実施です。

## リポジトリ同梱コーパスの利用

同梱の現行開発候補ja-conversation@0.5.0は自動で利用可能になり、Webでは通常画面の「日本語能力」カテゴリから選べます。手動取り込みは不要です。CLIのjapanese-setも同梱版を直接指定できます。corpus-repository-importは互換用として残します。ファイルをinboxへ複写せず、既存ImporterのSHA-256・件数・型・同一版不変検証を使用します。旧版はGitタグに保持し、既存DBの旧版と固定set_hashを維持します。新しい統合版は別のID・hashとして扱います。旧記録のprivateは配布のアクセス制御ではありません。

公開に伴う汚染、AI提供元の規約、用途制限は[配布方針](../datasets/japanese/README.md)に記録しています。実際の評価ログを含むエクスポートは公開しません。


## 通常のカテゴリ選択への統合

「新しいベンチマーク」内の「カテゴリと生成器」に17番の「日本語能力」を表示します。4項目はjapanese.single_turn / multi_turn / minimal_pair / response_selectionです。数学等と同時に選択し、通常の/sets→/runs経路で同じ固定セットを全選択モデルに配布します。日本語専用の作成タブは削除し、旧/#japaneseは通常の作成画面へ誘導します。旧単独API/CLIと旧結果は互換性のため保持します。

通常画面の問題数は論理問題数で、選択項目に最低1件ずつ割り当て、カテゴリ均等・同カテゴリ内項目均等に配分します。日本語の在庫上限・指定難易度に従い、同じカテゴリ内の残る在庫へ配分し、全体不足は停止します。MPはペアで1問・推論2回です。確定画面では論理問題数と実際の推論回数を表示します。日本語は固定データのみで、固定/動的割合は通常生成器へ適用します。日本語を含むセットは最大10,000論理問・11,500推論です。通常生成器だけのセットと、混在時の通常生成器への割当は既存上限8,000問を維持します。単独APIの40/30/15/15抽出と旧set_hashを変更しません。

固定データの項目は「固定データ・Preview」と表示して選択可能にします。verified生成器と偽って登録せず、人手確認・校正が未実施であることを共通の配分説明に記載します。選択自体をそのPreview条件での利用操作とし、旧単独画面だけに存在した別の取り込み・未確認チェック等は要求しません。抽出条件とコーパスhash、ルーブリック・タグ版を固定セットに保存します。

混在ランでは問題ごとのgrading_typeでルール採点を選び、通常問題の正答率の分母・カテゴリ重み・難易度分析に日本語の品質採点を混ぜません。共通の結果画面に日本語形式別の品質・正答率・採点率と既存の採点版操作を表示します。日本語の回答・判断だけを日本語集計へ入れ、保存回答の再採点、採点版比較、全ケースと採点履歴のアーカイブ復元を維持します。日本語を含まない旧セット作成とhashは従来経路のままです。
