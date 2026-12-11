from pathlib import Path
from typing import cast

from ase import Atoms
from ase.io import read

from stoms.atomsledger import (
    AggregationMemberInput,
    AtomsLedger,
    MethodSpec,
    Provenance,
    StructureSourceSpec,
)
from stoms.cli import main


def test_top_level_help_describes_report_options(capsys) -> None:
    try:
        main(["--help"])
    except SystemExit as error:
        assert error.code == 0
    else:
        raise AssertionError("--help should exit successfully")

    help_text = capsys.readouterr().out
    assert "aggregations report > report.html" in help_text
    assert (
        "--full-collapse  Collapse every nested detail block in the report"
        in help_text
    )
    assert "aggregations to-extxyz agg_... training.extxyz" in help_text
    assert "aggregations extract agg_... subset.ledger" in help_text
    assert "--include-node-energy      Include per-atom energies" in help_text


def test_aggregation_cli_lists_and_shows_grouped_audit_data(
    tmp_path: Path, capsys
) -> None:
    path = tmp_path / "project.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(
        kind="generated", name="sampler", parameters={"seed": 7}
    )
    provenance = Provenance(
        created_by="researcher",
        purpose="selection",
        tags=("project:test", "iteration:000"),
        notes="initial batch",
        metadata={"batch": 1},
    )
    first = cast(str, ledger.add_structure(Atoms("H2"), source, provenance))
    second = cast(
        str,
        ledger.add_structure(
            Atoms("He"),
            source,
            Provenance(created_by="researcher", purpose="selection"),
        ),
    )
    evaluation = ledger.add_evaluation(
        first,
        method=MethodSpec(
            method_identifier="mace-v1",
            family="MLIP",
            name="MACE",
            parameters={"cutoff": 5},
        ),
        properties={"energy": -1.0},
        provenance=Provenance(created_by="calculator", purpose="label"),
    )
    second_evaluation = ledger.add_evaluation(
        second,
        method=MethodSpec(
            method_identifier="mace-v1",
            family="MLIP",
            name="MACE",
        ),
        properties={"energy": -2.0},
        provenance=Provenance(created_by="calculator", purpose="label"),
    )
    aggregation = ledger.create_aggregation(
        name="selected",
        description="For the next calculation",
        metadata={"iteration": 0},
        members=(
            AggregationMemberInput(first, evaluation),
            AggregationMemberInput(second, second_evaluation),
        ),
        external_key="workflow:0:selected",
    )

    assert main(["--ledger", str(path), "aggregations", "list"]) == 0
    listed = capsys.readouterr().out
    assert f"ID: {aggregation.id}" in listed
    assert "Name: selected" in listed
    assert "Members: 2" in listed
    assert "Description: For the next calculation" in listed

    assert (
        main(["--ledger", str(path), "aggregations", "show", aggregation.id])
        == 0
    )
    shown = capsys.readouterr().out
    assert shown == (
        f"Aggregation: selected ({aggregation.id})\n"
        "Members: 2\n"
        "Description: For the next calculation\n"
        "Members:\n"
        f"  0: structure={first} formula=H2 atoms=2 source=sampler/generated "
        f"iteration=iteration:000 method=MACE/mace-v1 evaluation={evaluation} "
        "properties=energy [eV]\n"
        f"  1: structure={second} formula=He atoms=1 source=sampler/generated "
        f"iteration=- method=MACE/mace-v1 evaluation={second_evaluation} "
        "properties=energy [eV]\n"
    )

    assert (
        main(
            [
                "--ledger",
                str(path),
                "aggregations",
                "show",
                aggregation.id,
                "--details",
                "all",
            ]
        )
        == 0
    )
    detailed = capsys.readouterr().out
    assert '"name": "sampler"' in detailed
    assert '"method_identifier": "mace-v1"' in detailed
    assert '"created_by": "researcher"' in detailed
    assert "Structure sources:" in detailed
    assert "Methods:" in detailed
    assert "Structure provenance:" in detailed
    assert "Evaluation provenance:" in detailed

    assert (
        main(
            [
                "--ledger",
                str(path),
                "aggregations",
                "show",
                aggregation.id,
                "--details",
                "source",
                "--structure",
                second,
            ]
        )
        == 0
    )
    selected_detail = capsys.readouterr().out
    assert '"name": "sampler"' in selected_detail
    assert '"batch": 1' not in selected_detail

    assert (
        main(
            [
                "--ledger",
                str(path),
                "aggregations",
                "show",
                aggregation.id,
                "--format",
                "html",
            ]
        )
        == 0
    )
    page = capsys.readouterr().out
    assert page.startswith("<!doctype html>")
    assert "<details><summary>0:" in page
    assert "<details><summary>1:" in page
    assert (
        "sampler/generated | iteration:000 | MACE/mace-v1 | energy [eV]"
        in page
    )
    assert "sampler/generated | - | MACE/mace-v1 | energy [eV]" in page
    assert "<details open" not in page
    assert page.count("<details>") == page.count("</details>")
    assert "name:</span> <code>&quot;sampler&quot;</code>" in page
    assert "method_identifier:</span> <code>&quot;mace-v1&quot;</code>" in page
    assert "Structure provenance" in page
    assert "Evaluation provenance" in page

    assert (
        main(
            [
                "--ledger",
                str(path),
                "aggregations",
                "show",
                aggregation.id,
                "--format",
                "html",
                "--full-collapse",
            ]
        )
        == 0
    )
    fully_collapsed = capsys.readouterr().out
    assert "<details open" not in fully_collapsed

    assert main(["--ledger", str(path), "aggregations", "report"]) == 0
    report = capsys.readouterr().out
    assert report.startswith("<!doctype html>")
    assert "<h2>Index</h2>" in report
    assert f'href="#{aggregation.id}"' in report
    assert f'id="{aggregation.id}"' in report
    assert "Back to index" in report
    assert (
        "sampler/generated | iteration:000 | MACE/mace-v1 | energy [eV]"
        in report
    )
    assert "sampler/generated | - | MACE/mace-v1 | energy [eV]" in report

    destination = tmp_path / "training.extxyz"
    assert (
        main(
            [
                "--ledger",
                str(path),
                "aggregations",
                "to-extxyz",
                aggregation.id,
                str(destination),
                "--energy-label",
                "energy_ref",
                "--include-node-energy",
            ]
        )
        == 0
    )
    assert capsys.readouterr().out == f"Wrote 2 frames to {destination}\n"
    frames = read(destination, index=":")
    assert isinstance(frames, list)
    assert [frame.info["energy_ref"] for frame in frames] == [-1.0, -2.0]


def test_aggregation_cli_empty_list_and_errors(tmp_path: Path, capsys) -> None:
    path = tmp_path / "empty.ledger"
    AtomsLedger(path)
    assert main(["--ledger", str(path), "aggregations", "list"]) == 0
    assert capsys.readouterr().out == "No aggregations.\n"

    assert (
        main(["--ledger", str(path), "aggregations", "show", "agg_missing"])
        == 1
    )
    error = capsys.readouterr()
    assert error.out == ""
    assert error.err.startswith("error:")

    assert (
        main(
            [
                "--ledger",
                str(tmp_path / "missing.ledger"),
                "aggregations",
                "list",
            ]
        )
        == 1
    )
    assert "readable regular file" in capsys.readouterr().err


def test_aggregation_cli_rejects_directory(tmp_path: Path, capsys) -> None:
    directory = tmp_path / "ledger-directory"
    directory.mkdir()
    assert main(["--ledger", str(directory), "aggregations", "list"]) == 1
    assert "readable regular file" in capsys.readouterr().err


def test_aggregation_cli_extracts_one_aggregation(
    tmp_path: Path, capsys
) -> None:
    path = tmp_path / "project.ledger"
    ledger = AtomsLedger(path)
    source = StructureSourceSpec(kind="generated", name="sampler")
    provenance = Provenance(created_by="researcher", purpose="selection")
    kept = cast(str, ledger.add_structure(Atoms("H2"), source, provenance))
    other = cast(str, ledger.add_structure(Atoms("He"), source, provenance))
    evaluation = ledger.add_evaluation(
        kept,
        method=MethodSpec(
            method_identifier="mace-v1", family="MLIP", name="MACE"
        ),
        properties={"energy": -1.0},
        provenance=Provenance(created_by="calculator", purpose="label"),
    )
    aggregation = ledger.create_aggregation(
        name="selected",
        members=(AggregationMemberInput(kept, evaluation),),
    )
    ledger.create_aggregation(
        name="other", members=(AggregationMemberInput(other),)
    )
    destination = tmp_path / "subset.ledger"
    command = [
        "--ledger",
        str(path),
        "aggregations",
        "extract",
        aggregation.id,
        str(destination),
    ]

    assert main(command) == 0
    assert capsys.readouterr().out == (
        f"Wrote aggregation {aggregation.id} with 1 structures and "
        f"1 evaluations to {destination}\n"
    )
    extracted = AtomsLedger.open(destination)
    assert [summary.id for summary in extracted.list_aggregations()] == [
        aggregation.id
    ]
    assert [
        record.id for record in extracted.repository.iter_structures()
    ] == [kept]

    assert main(command) == 1
    assert "pass --overwrite" in capsys.readouterr().err
    assert main([*command, "--overwrite"]) == 0
    assert capsys.readouterr().err == (
        f"warning: --overwrite replaces {destination}, a ledger with "
        "1 aggregations, 1 structures and 1 evaluations\n"
    )
    notes = tmp_path / "notes.txt"
    notes.write_text("not a ledger\n")
    replace_notes = [*command[:-1], str(notes), "--overwrite"]
    assert main(replace_notes) == 0
    assert "a file that is not a ledger" in capsys.readouterr().err

    assert (
        main(
            [
                "--ledger",
                str(path),
                "aggregations",
                "extract",
                aggregation.id,
                str(path),
                "--overwrite",
            ]
        )
        == 1
    )
    error = capsys.readouterr().err
    assert "destination is the source ledger" in error
    assert "warning" not in error
    assert len(AtomsLedger.open(path).list_aggregations()) == 2


def test_version_prints_the_installed_version(capsys) -> None:
    from importlib.metadata import version

    try:
        main(["--version"])
    except SystemExit as error:
        assert error.code == 0
    else:
        raise AssertionError("--version should exit successfully")
    assert capsys.readouterr().out.strip() == f"stoms {version('stoms')}"


def test_empty_start_cli_invocations_call_serve_empty(
    monkeypatch, tmp_path: Path, capsys
) -> None:
    import pytest

    import stoms.web as web

    calls: list[dict[str, object]] = []

    def fake_serve_empty(
        *, host: str, port: int, open_browser: bool, access: object
    ) -> None:
        calls.append(
            {
                "host": host,
                "port": port,
                "open_browser": open_browser,
                "access": access,
            }
        )

    monkeypatch.setattr(web, "serve_empty", fake_serve_empty)

    assert main([]) == 0
    assert main(["--open", "--port", "0"]) == 0
    assert main(["serve", "--port", "0"]) == 0
    assert main(["web", "--open", "--port", "0"]) == 0

    assert [(c["host"], c["port"], c["open_browser"]) for c in calls] == [
        ("127.0.0.1", 8765, False),
        ("127.0.0.1", 0, True),
        ("127.0.0.1", 0, False),
        ("127.0.0.1", 0, True),
    ]

    with pytest.raises(SystemExit):
        main(["serve", "--link-page", str(tmp_path)])
    assert "--link-page works only with --ledger" in capsys.readouterr().err

    with pytest.raises(SystemExit):
        main(["web", "--frames", ":5"])
    assert "--frames works only with --file" in capsys.readouterr().err
