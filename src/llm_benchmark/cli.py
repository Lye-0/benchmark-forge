import asyncio
import json
import os
from pathlib import Path

import typer

from llm_benchmark.domain import SetConfig
from llm_benchmark.generators import REGISTRY, registry_tree
from llm_benchmark.reports import export_report
from llm_benchmark.runner import Scheduler, summarize
from llm_benchmark.sets import build_set
from llm_benchmark.storage import Store

app = typer.Typer(help="Benchmark Forge / ローカルで再現可能なLLM評価", no_args_is_help=True)


def store(*, bundled: bool = False) -> Store:
    db = Store(Path(os.environ.get("FORGE_DATA_DIR", ".benchmark-forge")))
    if bundled:
        from llm_benchmark.japanese_repository import ensure_repository_corpora

        ensure_repository_corpora(db)
    return db


@app.command()
def generators():
    """登録された16カテゴリと検証済み生成器を表示。"""
    typer.echo(json.dumps(registry_tree(), ensure_ascii=False, indent=2))


@app.command()
def generate(
    count: int = 24,
    seed: int = 42,
    fixed_ratio: float = 0.5,
    difficulty_min: float = 0,
    difficulty_max: float = 100,
    generators: str = "",
    output: Path | None = None,
):
    """問題セットを確定・保存（出力ファイルは参照解答を含むためモデルに渡さない）。"""
    try:
        ids = generators.split(",") if generators else list(REGISTRY)
        frozen = build_set(
            SetConfig(
                generator_ids=ids,
                count=count,
                seed=seed,
                fixed_ratio=fixed_ratio,
                difficulty_min=difficulty_min,
                difficulty_max=difficulty_max,
            ),
            store(),
        )
        store().save_set(frozen)
        if output:
            with output.open("x", encoding="utf-8") as file:
                file.write(frozen.model_dump_json(indent=2))
        typer.echo(
            json.dumps(
                {
                    "set_id": frozen.set_id,
                    "set_hash": frozen.set_hash,
                    "count": len(frozen.problems),
                    "warnings": frozen.warnings,
                },
                ensure_ascii=False,
            )
        )
    except (ValueError, FileExistsError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command()
def run(set_id: str, models: str = "mock-reference"):
    """同一の確定セットをモデルごとに順次評価。Mockはソフトウェア診断専用。"""

    async def execute():
        db = store()
        scheduler = Scheduler(db)
        scheduler.start()
        try:
            if db.get_set(set_id).config.evaluation_mode == "code":
                await scheduler.sandbox.verify()
            ids = await scheduler.create_checked(set_id, models.split(","))
            await scheduler.queue.join()
            for id in ids:
                typer.echo(json.dumps(summarize(db, id, detail=False), ensure_ascii=False))
        finally:
            await scheduler.close()

    try:
        asyncio.run(execute())
    except (ValueError, KeyError, RuntimeError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command()
def report(
    run_id: str, format: str = "markdown", output: Path | None = None, compress: bool = False
):
    """CSV/JSONL/Markdownを出力。既存ファイルは上書きしない。"""
    try:
        content, _ = export_report(summarize(store(), run_id), format)
        if compress and not output:
            raise ValueError("圧縮時は--outputを指定してください")
        if output:
            import gzip

            with (
                gzip.open(output, "xt", encoding="utf-8")
                if compress
                else output.open("x", encoding="utf-8") as file
            ):
                file.write(content)
        else:
            typer.echo(content)
    except (ValueError, KeyError, FileExistsError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command()
def serve(port: int = int(os.environ.get("FORGE_API_PORT", "8000"))):
    """APIおよびビルド済みUIを127.0.0.1で起動。"""
    import uvicorn

    from llm_benchmark.api import create_app

    if not 1 <= port <= 65535:
        raise typer.BadParameter("ポートは1〜65535です")
    uvicorn.run(create_app(), host="127.0.0.1", port=port)


@app.command("archive")
def archive(run_id: str, output: Path, compress: bool = False):
    """全問題・結果・試行を逐次JSONLへ出力。未回答問題も保持。"""
    import gzip

    from llm_benchmark.reports import stream_jsonl

    db = store()
    try:
        db.run_status(run_id)
        with (
            gzip.open(output, "xt", encoding="utf-8")
            if compress
            else output.open("x", encoding="utf-8") as file
        ):
            for line in stream_jsonl(db, run_id):
                file.write(line)
    except (OSError, ValueError, KeyError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("archive-split")
def archive_split(
    run_id: str,
    output: Path,
    part_mib: int = typer.Option(64, min=1, max=4096),
    compress: bool = False,
):
    """新規フォルダーへ分割JSONLとSHA-256マニフェストを出力。"""
    from llm_benchmark.archive import split_archive

    try:
        manifest = split_archive(store(), run_id, output, part_mib * 1024 * 1024, compress)
        typer.echo(json.dumps({"parts": len(manifest["parts"]), "records": manifest["records"]}))
    except (OSError, ValueError, KeyError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("archive-verify")
def archive_verify(directory: Path):
    """分割ファイルの欠落・サイズ・SHA-256を検証（真正性や採点の検証ではない）。"""
    from llm_benchmark.archive import verify_archive

    try:
        typer.echo(json.dumps(verify_archive(directory), ensure_ascii=False))
    except (OSError, ValueError, KeyError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("tool-set")
def tool_set(mode: str = "native-tools", count: int = 5, seed: int = 42):
    """native-tools / agentの独立セットを作成。"""
    from llm_benchmark.tool_eval import ToolConfig, build_tool_set

    frozen = build_tool_set(ToolConfig.model_validate({"mode": mode, "count": count, "seed": seed}))
    store().save_set(frozen)
    typer.echo(frozen.set_id)


@app.command("code-set")
def code_set(count: int = 5, seed: int = 42):
    """隔離採点用のコード生成セットを作成。"""
    from llm_benchmark.code_eval import CodeConfig, build_code_set

    frozen = build_code_set(CodeConfig(count=count, seed=seed))
    store().save_set(frozen)
    typer.echo(frozen.set_id)


@app.command("model-fingerprint")
def model_fingerprint(path: Path, output: Path):
    """重みをロードせずSHA-256一覧を新規ファイルへ保存。大きいモデルは時間がかかります。"""
    from llm_benchmark.fingerprint import fingerprint_model

    try:
        if output.exists():
            raise FileExistsError("出力先は既に存在します")
        if path.is_dir() and output.resolve().is_relative_to(path.resolve()):
            raise ValueError("マニフェストはモデルディレクトリの外へ保存してください")
        manifest = fingerprint_model(path)
        with output.open("x", encoding="utf-8") as file:
            json.dump(manifest, file, ensure_ascii=False, indent=2)
            file.write("\n")
        typer.echo(manifest["manifest_sha256"])
    except (OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("model-register")
def model_register(path: Path):
    """ローカルJSON設定からモデルを登録。認証情報は含めない。"""
    from llm_benchmark.adapters import validate_endpoint
    from llm_benchmark.domain import ModelConfig

    try:
        with path.open("rb") as file:
            model = ModelConfig.model_validate_json(file.read(10001))
        validate_endpoint(model.endpoint)
        store().save_model(model)
        typer.echo(model.model_id)
    except (OSError, ValueError):
        typer.echo("モデル設定を読み込めません（内容は非表示）", err=True)
        raise typer.Exit(1) from None


@app.command("resume")
def resume(run_id: str, retry: bool = False):
    """停止したランを再開。--retryは失敗のみ再試行し過去の試行を保持。"""

    async def execute():
        db = store()
        scheduler = Scheduler(db)
        scheduler.start()
        try:
            saved = db.run(run_id)
            if db.get_set(saved["set_id"]).config.evaluation_mode == "code":
                check = await scheduler.sandbox.verify()
                if not check["available"]:
                    raise RuntimeError(check["reason"])
            await scheduler.control_checked(run_id, "retry" if retry else "resume")
            await scheduler.queue.join()
            typer.echo(json.dumps(summarize(db, run_id, detail=False), ensure_ascii=False))
        finally:
            await scheduler.close()

    try:
        asyncio.run(execute())
    except (ValueError, KeyError, RuntimeError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("calibration")
def calibration(run_id: str, output: Path):
    """実モデルの観測を校正用JSONLへ出力。Mock・未完了ランは拒否。"""
    from llm_benchmark.analysis import calibration_rows

    try:
        rows = calibration_rows(summarize(store(), run_id))
        with output.open("x", encoding="utf-8") as file:
            for row in rows:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
    except (ValueError, KeyError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("calibration-analysis")
def calibration_analysis(run_ids: str, output: Path):
    """同じセットの実モデル2〜10件を記述集計。校正済み難易度には変換しない。"""
    from llm_benchmark.calibration import analyze_calibration

    try:
        ids = run_ids.split(",")
        if not 2 <= len(ids) <= 10:
            raise ValueError("ランIDをカンマ区切りで2〜10件指定してください")
        db = store()
        result = analyze_calibration([summarize(db, id) for id in ids])
        with output.open("x", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
    except (ValueError, KeyError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("speed-probe")
def speed_probe(input_repetitions: int = 100, output_repetitions: int = 32, repetitions: int = 3):
    """能力評価と区別した速度試験セットを確定。forge runで評価可能。"""
    from llm_benchmark.speed_probe import SpeedConfig, build_speed_probe

    frozen = build_speed_probe(
        SpeedConfig(
            input_repetitions=input_repetitions,
            output_repetitions=output_repetitions,
            repetitions=repetitions,
        )
    )
    store().save_set(frozen)
    typer.echo(
        json.dumps({"set_id": frozen.set_id, "warnings": frozen.warnings}, ensure_ascii=False)
    )


@app.command("sandbox-check")
def sandbox_check():
    """固定Dockerイメージ上で通信・権限・資源制限を実検証（自動pullなし）。"""
    from llm_benchmark.sandbox import DockerSandbox

    result = asyncio.run(DockerSandbox().verify())
    typer.echo(json.dumps(result, ensure_ascii=False))
    if not result["available"]:
        raise typer.Exit(1)


@app.command("import-holdout")
def holdout_import(path: Path):
    """私有JSONLを検証しローカルDBに確定保存。外部送信なし。"""
    from llm_benchmark.holdout import import_holdout

    try:
        with path.open("rb") as file:
            data = file.read(900_001)
        frozen = import_holdout(data.decode("utf-8"))
        store().save_set(frozen)
        typer.echo(
            json.dumps(
                {
                    "set_id": frozen.set_id,
                    "set_hash": frozen.set_hash,
                    "count": len(frozen.problems),
                }
            )
        )
    except (ValueError, OSError):
        typer.echo(
            "取り込みに失敗しました。JSONL形式・サイズ・読取権限を確認してください", err=True
        )
        raise typer.Exit(1) from None


@app.command("doctor")
def doctor(torch: bool = False, gpu: bool = False):
    """OS/機器構成を診断。--torchでCUDA、--gpuでGPU全体の単発計測。"""
    import platform

    from llm_benchmark.environment import (
        backend_versions,
        gpu_status,
        hardware_inventory,
        torch_status,
    )

    report = {"os": platform.system(), **hardware_inventory(), "packages": backend_versions()}
    if torch:
        report["torch"] = torch_status()
    if gpu:
        report["gpu_sample"] = gpu_status()
    typer.echo(json.dumps(report, ensure_ascii=True, indent=2))


@app.command("corpus-import")
def corpus_import(path: Path):
    """評価専用JSONLコーパスをmanifestから検証・取り込み。"""
    from llm_benchmark.japanese import import_corpus

    try:
        typer.echo(json.dumps(import_corpus(store(bundled=True), path), ensure_ascii=False))
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("corpus-repository-list")
def corpus_repository_list():
    """clone/pull済みのリポジトリに同梱された版を一覧表示。"""
    from llm_benchmark.japanese_repository import repository_corpora

    try:
        typer.echo(json.dumps(repository_corpora(), ensure_ascii=False, indent=2))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command("corpus-repository-import")
def corpus_repository_import(corpus_key: str | None = None):
    """同梱コーパスをその場で検証しローカルDBへ取り込み（ファイル複製なし）。"""
    from llm_benchmark.japanese_repository import import_repository_corpus

    try:
        typer.echo(
            json.dumps(
                import_repository_corpus(store(bundled=True), corpus_key), ensure_ascii=False
            )
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command("corpus-list")
def corpus_list():
    from llm_benchmark.japanese import corpora

    db = store(bundled=True)
    typer.echo(json.dumps(corpora(db), ensure_ascii=False))


@app.command("japanese-set")
def japanese_set(config: Path):
    """JSON設定で層化抽出。従来評価と独立したPreviewセットを固定。"""
    from llm_benchmark.holdout import strict_json
    from llm_benchmark.japanese import build_japanese_set
    from llm_benchmark.japanese_schema import JapaneseConfig

    try:
        value = JapaneseConfig.model_validate(strict_json(config.read_text(encoding="utf-8")))
        db = store(bundled=True)
        frozen = build_japanese_set(db, value)
        db.save_set(frozen)
        typer.echo(
            json.dumps(
                {
                    "set_id": frozen.set_id,
                    "set_hash": frozen.set_hash,
                    "logical_count": frozen.metadata["japanese"]["logical_count"],
                    "inference_count": len(frozen.problems),
                },
                ensure_ascii=False,
            )
        )
    except (ValueError, OSError) as exc:
        typer.echo("日本語セット設定・対象データを確認してください", err=True)
        raise typer.Exit(1) from exc


@app.command("japanese-score")
def japanese_score(run_id: str, index: int, path: Path):
    """保存済み回答へ版・評価者を明記した人手採点を追加。"""
    from llm_benchmark.holdout import strict_json
    from llm_benchmark.japanese_grading import HumanScore, human_score

    try:
        value = HumanScore.model_validate(strict_json(path.read_text(encoding="utf-8")))
        typer.echo(
            json.dumps(human_score(store(bundled=True), run_id, index, value), ensure_ascii=False)
        )
    except (ValueError, OSError, KeyError) as exc:
        typer.echo("採点データ・回答・採点版を確認してください", err=True)
        raise typer.Exit(1) from exc


@app.command("japanese-judge")
def japanese_judge(run_id: str, judge_model_id: str, edition: str):
    """独立した登録済みローカルモデルで採点。問題生成や学習は行わない。"""
    from llm_benchmark.japanese_grading import JudgeRequest, judge_run

    try:
        value = JudgeRequest(judge_model_id=judge_model_id, edition=edition)
        typer.echo(
            json.dumps(
                asyncio.run(judge_run(store(bundled=True), run_id, value)), ensure_ascii=False
            )
        )
    except (ValueError, RuntimeError, KeyError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("japanese-report")
def japanese_report(run_id: str, edition: str = "rule", output: Path | None = None):
    """採点版ごとの品質・正答率・coverageを表示。私有結果の外部共有は禁止。"""
    from llm_benchmark.japanese_grading import japanese_summary

    try:
        content = json.dumps(
            japanese_summary(store(bundled=True), run_id, edition), ensure_ascii=False, indent=2
        )
        if output:
            with output.open("x", encoding="utf-8") as stream:
                stream.write(content)
        else:
            typer.echo(content)
    except (ValueError, KeyError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("japanese-restore")
def japanese_restore(path: Path):
    """私有JSONL/gzipアーカイブを復元。既存ランは上書きせず、稼働中は一時停止に変換。"""
    from llm_benchmark.japanese_archive import restore_japanese_archive

    try:
        typer.echo(
            json.dumps(restore_japanese_archive(store(bundled=True), path), ensure_ascii=False)
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@app.command("corpus-quality")
def corpus_quality_report(corpus_key: str, output: Path):
    """非公開の分布・候補検査をJSONへ保存。言語品質の採用判定とは別。"""
    from llm_benchmark.japanese_quality import corpus_quality

    try:
        report = corpus_quality(store(bundled=True), corpus_key)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        typer.echo("非公開の品質集計を書き出しました（人手確認・実測校正ではありません）")
    except (ValueError, KeyError, OSError) as exc:
        typer.echo("コーパスまたは新規出力先を確認してください（内容は非表示）", err=True)
        raise typer.Exit(1) from exc


@app.command("japanese-compare-judges")
def japanese_compare_judges(run_id: str, left: str, right: str):
    """Compare two scoring editions on the same saved answers."""
    from llm_benchmark.japanese_grading import compare_judges

    try:
        typer.echo(
            json.dumps(
                compare_judges(store(bundled=True), run_id, left, right),
                ensure_ascii=False,
                indent=2,
            )
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


if __name__ == "__main__":
    app()
