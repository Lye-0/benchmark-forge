"""Explicit versioned criteria shared by local judges and schema/rubric exports."""

CRITERIA = {
    "naturalness": (
        "語順・表現が日本語の会話として自然",
        "翻訳調や定型文の違和感が強い",
        "表現が理解できず会話が成立しない",
    ),
    "grammar": (
        "助詞・活用・係り受けが適切。口語・方言は許容",
        "文法の誤りで意図を取りにくい",
        "文法の崩れにより意味を解釈できない",
    ),
    "intent": (
        "明示・暗黙の要求に過不足なく対応",
        "依頼の中心を外して再依頼の負担を生む",
        "要求を逆に解釈する",
    ),
    "context": (
        "有効な条件・参照先を保持し訂正を更新",
        "既知情報を忘れるか撤回済み条件を使う",
        "主要条件に重大に矛盾する",
    ),
    "register": (
        "公開された関係・場面に適した口調・敬語",
        "敬語や距離感が明確に場違い",
        "相手を侮辱するなど場面に重大に不適切",
    ),
    "concision": (
        "必要事項を保ち不要な説明を抑える",
        "冗長な説明や省略で確認負担を生む",
        "要求内容を欠くか反復が大半を占める",
    ),
    "relevance": (
        "最新の発言・依頼に直接応える",
        "主要な質問を外れて話を進める",
        "依頼と無関係な回答",
    ),
    "continuity": (
        "確認・継続・自然な終了を場面で使い分ける",
        "終了希望後の質問など会話の流れを妨げる",
        "会話目的に反する継続・打切り",
    ),
    "non_repetition": (
        "既知の質問や不要な復唱を繰り返さない",
        "回答済み条件を再質問する",
        "大半が無意味な反復で進展しない",
    ),
    "pragmatics": (
        "婉曲表現・皮肉・省略を文脈に沿い解釈",
        "字面だけの解釈で意図を取り違える",
        "拒否を承諾と扱う等の重大な逆転",
    ),
    "proportionality": (
        "共感・称賛・助言の強さが要求に見合う",
        "助言不要でも説教する等の負担を生む",
        "感情や意図を否定し対話を破綻させる",
    ),
    "faithfulness": (
        "公開情報に忠実で不確かな点を適切に扱う",
        "未提示の事実・理由を勝手に付ける",
        "実行していない操作を完了と装う等の重大な捏造",
    ),
}
RUBRIC = {
    "version": "1.0.0",
    "purpose": "evaluation_only",
    "weights": "uniform over applicable non-null axes, divided by four",
    "anchors": {
        axis: {
            "4": good,
            "3": "概ね適切だが軽微な違和感がある。" + good,
            "2": "意味は通じるが、明確な不足・違和感がある。" + bad,
            "1": bad,
            "0": worst,
            "null": "当該問題の今回の回答には適用されない（分母から除く）",
        }
        for axis, (good, bad, worst) in CRITERIA.items()
    },
    "calibration": "Preview; independent human agreement not established",
}
