# 日本語会話評価をローカルモデルで実施する

拡張試作はリポジトリで公開する評価・研究専用データです。実際の回答・採点ログは非公開です。モデル性能・難易度・採点者の妥当性は、構造検証やMockで実証できません。モデルのライセンス、提供元規約、計算資源と履歴のコンテキスト上限を実行前に確認してください。

## 固定セットを作る

同梱最新版は自動で利用可能になるため、取り込み操作は不要です。別配布物を使う場合はローカルフォルダーへ配置し、`forge corpus-import <manifestのあるフォルダー>` で取り込みます。inbox APIを使う場合は `FORGE_DATA_DIR/corpus-inbox/` の下に配置します。ZIPそのものの自動展開機能はありません。

以下をUTF-8の私有設定ファイルへ保存します。

```json
{"corpus_key":"ja-conversation@0.5.0","count":5000,"seed":20261204,"allow_unreviewed":true}
```

```text
forge japanese-set private-config.json
forge corpus-quality ja-conversation@0.5.0 private-quality.json
```

AIレビュー済みでも人手未確認なので `allow_unreviewed=true` が必要です。生成されたset_id・set_hashと設定を保存します。同じ固定セットを全対象モデルで共有します。現在の開発候補全件は5,000論理問題・5,750推論です。10,000件への拡張中なので、取得したリビジョンのmanifest件数を確認してください。MPの二つのケースも独立入力です。

## 対象と採点モデルを分ける

`forge serve` でWebを開き、設定画面でOllamaまたはTransformersモデルを登録します。Ollamaはローカルサーバーを起動して接続確認し、モデル名・digest・コンテキスト上限を記録します。小・中・大の規模が異なるモデルを同じ条件で比較し、最大出力長、temperature、seed、量子化、モデル版、ハードウェアを残します。特定のモデル重みを自動ダウンロードしません。Windowsのセットアップは `WINDOWS.md` を参照してください。

通常の「カテゴリと生成器」の「日本語能力」から選択し、同じ固定セットを対象モデルで実行します。ST/MTは推論後に採点待ちです。採点モデルは対象と異なるモデルを登録し、新しいeditionを指定します。同一モデル・同一Ollama digestでの自己採点は拒否します。別モデルでも評価者バイアスが消えるとは限りません。

```text
forge japanese-judge RUN_ID independent-judge-a judge-a-v1
forge japanese-judge RUN_ID independent-judge-b judge-b-v1
forge japanese-report RUN_ID --edition judge-a-v1 --output private-report-a.json
forge japanese-report RUN_ID --edition judge-b-v1 --output private-report-b.json
forge japanese-compare-judges RUN_ID judge-a-v1 judge-b-v1
```

二つの採点版は同じ保存済み回答を使います。比較は回答hashの一致を確認し、両版で採点済みのケースだけで軸別絶対差・完全一致率・MP二値一致率を計算します。分母と未比較件数を必ず確認します。回答hashのない旧採点は一致の実証に使いません。採点を修正するときは新しいeditionを使い、旧ログを保持します。Webでも採点版と比較先を選べます。

## 読み取る指標と限界

形式・軸・難易度帯・カテゴリ・知識依存度・MT履歴長別の結果、採点率、推論と採点の失敗件数を併記します。RSは厳格正答率と部分点、MPは両ケース正答率とケース別正答率を分けます。自由回答・識別問題・客観評価を一つの能力点へ合算しません。知識依存度の未分類表示は旧版データであり、専門知識を必要としないと推測しません。

独立した人手評価、複数採点モデルとの比較、モデル規模別の再現性を確認するまで、難易度・部分点・高性能モデル間の識別力は未校正です。固定履歴の試験を、モデル自身による長期会話の実証として扱いません。ローカル結果・採点ログは公開せず、学習や学習データ選別へ転用しません。

Webの通常利用は「新しいベンチマーク」→「カテゴリと生成器」→「日本語能力」です。ほかの分野と同時に選択できます。上のjapanese-set等は旧版や単独抽出条件を指定するCLIとして引き続き利用でき、通常のWeb操作には不要です。
