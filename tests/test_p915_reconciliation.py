"""Phase 9.15: the final acceptance reconciliation must stay truthful and auditable (docs/phase9-final-acceptance-reconciliation.md)."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

DOC = Path(__file__).resolve().parents[1] / "docs" / "phase9-final-acceptance-reconciliation.md"
TEXT = DOC.read_text(encoding="utf-8")
STATUSES = {"PASS", "FAIL", "BLOCKED", "MANUAL", "NOT RUN"}
CLASSES = {"OFFLINE-TESTED", "WINDOWS-VERIFIED", "LIVE-SQL-VERIFIED", "OWNER-BLOCKED", "OWNER-MANUAL", "NOT-INTEGRATED"}
PROVENANCE = {"ENG-RUN", "ENG-RAW", "OWNER-DOC", "OWNER-SUPPLIED", "NONE"}


def matrix():
    rows = []
    for line in TEXT.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("| ") and len(cells) == 8 and re.fullmatch(r"[OWRSMGP]\d+o?", cells[0]):
            rows.append(dict(id=cells[0], status=cells[2].strip("*"), evidence=cells[3], provenance=cells[4], gate=cells[6]))
    return rows


def test_every_check_uses_the_fixed_vocabulary_and_ids_are_unique():
    rows = matrix()
    assert len(rows) >= 70 and len({r["id"] for r in rows}) == len(rows)
    for r in rows:
        assert r["status"] in STATUSES and r["evidence"] in CLASSES and r["provenance"] in PROVENANCE and r["gate"] in ("mandatory", "supporting"), r


def test_no_check_passes_without_evidence_and_blocked_or_not_run_are_never_passes():
    for r in matrix():
        if r["provenance"] == "NONE":
            assert r["status"] in ("NOT RUN", "BLOCKED", "MANUAL"), r
        if r["status"] == "BLOCKED":
            assert r["evidence"] == "OWNER-BLOCKED", r
        if r["status"] == "MANUAL":
            assert r["evidence"] == "OWNER-MANUAL" and r["provenance"] == "NONE", r  # a manual step is never presented as a result
        if r["status"] == "PASS" and r["evidence"] == "OFFLINE-TESTED":
            assert r["provenance"] == "ENG-RUN", r  # offline evidence is engineering's own run, never presented as live


def test_live_governed_checks_stay_blocked_and_are_separate_from_the_offline_rows():
    rows = {r["id"]: r for r in matrix()}
    for n in range(1, 7):
        assert rows[f"G{n}"]["status"] == "BLOCKED" and rows[f"G{n}o"]["status"] == "PASS" and rows[f"G{n}o"]["evidence"] == "OFFLINE-TESTED"


def test_the_stated_totals_equal_the_matrix_and_the_outcome_is_not_ready():
    rows = matrix()
    total = Counter(r["status"] for r in rows)
    mand = Counter(r["status"] for r in rows if r["gate"] == "mandatory")
    assert len(rows) == 76
    assert f"Master scorecard ({len(rows)} unique checks): PASS {total['PASS']}, FAIL {total['FAIL']}, BLOCKED {total['BLOCKED']}, MANUAL {total['MANUAL']}, NOT RUN {total['NOT RUN']}." in TEXT
    assert f"PASS {mand['PASS']}, FAIL {mand['FAIL']}, BLOCKED {mand['BLOCKED']}, MANUAL {mand['MANUAL']}, NOT RUN {mand['NOT RUN']}." in TEXT
    assert "**Outcome: NOT READY — OWNER APPROVALS REMAIN.**" in TEXT and "READY FOR OWNER SIGN-OFF" not in TEXT.replace("NOT READY", "")
    assert mand["BLOCKED"] > 0, "owner gates remain, so Phase 9 cannot be reported as complete"


def test_the_five_part_disposition_is_stated_and_only_engineering_and_the_live_baseline_are_positive():
    for line in ("| Engineering implementation | **COMPLETE**", "| Live infrastructure and security baseline | **VERIFIED**", "| Full Phase 9 acceptance | **INCOMPLETE**",
                 "| Production readiness | **NOT READY**", "| Phase 10 entry | **NOT READY**"):
        assert line in TEXT, line
    assert "Recommendation: NOT READY for Phase 10" in TEXT


def test_the_live_service_checks_pass_from_the_raw_report_and_the_runner_scorecards_are_not_added():
    rows = {r["id"]: r for r in matrix()}
    for n in range(1, 9):
        assert rows[f"M{n}"]["status"] == "PASS" and rows[f"M{n}"]["evidence"] == "WINDOWS-VERIFIED" and rows[f"M{n}"]["provenance"] == "ENG-RAW", n
    assert rows["W13"]["status"] == "MANUAL" and rows["W8"]["provenance"] == "ENG-RAW"
    assert "PASS 32 / FAIL 0 / BLOCKED 7 / NOT RUN 6" in TEXT and "(45 rows)" in TEXT and "PASS 24, FAIL 1, BLOCKED 7, NOT RUN 8, 40 rows" in TEXT
    mapped = [l for l in TEXT.split("## 4. The runner scorecard")[1].split("### The 15 December FAIL")[0].splitlines() if re.match(r"\| (A\d|B:|C1|O\d)", l)]
    assert len(mapped) == 45 and all(not l.rstrip().endswith("| ? |") for l in mapped)
    assert Counter(l.split("|")[3].strip() for l in mapped) == Counter({"PASS": 32, "NOT RUN": 6, "BLOCKED": 7})


def test_the_archived_evidence_files_are_identified_by_hash_and_size():
    for sha in ("47ec26bda511ebb22c7e6f804606ee6bb7eddc4acea956eb942b968f94513e4d", "ca4c0a96918f296aa16257a6959d3478690a5cfad77803ff53c2c50f4f3ce8f5",
                "c4b1ff44d105300b17204e18b6a0a9eb83e62d07a26e9cb13f4a32f3292e8a5c",
                "d93f5021bde64810044634ba6d6d31753cb668c020d797716e101b6f7baef27b", "7592fd8d9f977915f9fa4f9ce8806553b0b493ac0a3ec3799b18075c628cf4e5"):
        assert sha in TEXT
    assert "30,063" in TEXT and "15,369" in TEXT and "6,259" in TEXT and "17,169" in TEXT and "6,921" in TEXT


def test_the_two_client_certificate_fingerprints_are_both_recorded_and_not_confused():
    assert "49dd3a80dad9f4936ef7ea8a36a9e458cadee6f52f7e219183052f6caa87195d" in TEXT and "b6002d2e0e466df46c3992ee74d7bbda6e37c15ad94c4efb72e610d2cd47c234" in TEXT
    assert "A pin comparison, not proof of a live connection" in TEXT


def test_the_owner_register_contains_no_approval_and_keeps_the_disabled_capabilities_disabled():
    section = TEXT.split("## 9. Owner approval register")[1].split("## 10.")[0]
    states = [re.split(r"\s*\|\s*", line.strip("| "))[2] for line in section.splitlines() if re.match(r"\| \d+ \|", line)]
    assert len(states) >= 17 and set(states) <= {"NOT DECIDED", "NOT REQUESTED", "NOT ENABLED", "IDENTIFIED"}, states
    assert states.count("IDENTIFIED") == 1 and "| 13 | Which PKI folder is live | IDENTIFIED |" in section  # identification only; no approval or sign-off state exists
    assert "Class B and Class D" in section and "operation:propose" in section and "approval:decide" in section


def test_the_cited_runner_summary_is_traced_to_the_16_dec_file_and_provenance_is_explicit():
    assert "the 16 Dec run-after-start report; read and hashed; figures match" in TEXT and "OWNER-SUPPLIED" in TEXT


def test_no_machine_instance_or_personal_names_in_the_report():
    for banned in ("Rahesh" + "Laptop", "SQLEXPRESS" + "03", "C:\\Rahesh", "\\" + "rahes"):
        assert banned not in TEXT


def test_the_active_pki_directory_is_identified_by_owner_supplied_evidence_without_implying_a_security_sign_off():
    rows = {r["id"]: r for r in matrix()}
    assert rows["P1"]["status"] == "PASS" and rows["P1"]["provenance"] == "OWNER-SUPPLIED"
    assert "PKI-99a7ba6e61f34d3db45e5b78c95d55c1" in TEXT and "Identification only" in TEXT
    assert "| 10 | Security sign-off on ACL and PKI state | NOT DECIDED |" in TEXT
