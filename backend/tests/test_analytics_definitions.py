"""Phase 3 analytics definitions on an 8-deal hand-computed fixture.

Every expected number below was computed by hand from the seed table in
_seed(); nothing mirrors the implementation. Deals: A won+handover (revised,
repeat views), B accepted, C lost after send, D open in revision, E open
lead, F lost before send, G accepted unviewed, H open sent unviewed with no
sent-version snapshot.
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("CIP_DATA_DIR", tempfile.mkdtemp(prefix="cip-analytics-test-"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

JAN1 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _d(month, day):
    return datetime(2026, month, day, tzinfo=timezone.utc)


def _seed():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import models  # noqa: F401
    from app.db import Base
    from app.models import Artifact, ArtifactKind, LifecycleEvent, Project, ProjectStatus

    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()

    def deal(name, stage, created, events, status=ProjectStatus.draft, **kw):
        p = Project(name=name, client_name=name, lifecycle_stage=stage,
                    status=status, created_at=created, **kw)
        s.add(p)
        s.flush()
        prev = None
        for to_stage, at in events:
            s.add(LifecycleEvent(project_id=p.id, from_stage=prev,
                                 to_stage=to_stage, actor="user:admin", at=at))
            prev = to_stage
        return p

    def proposal(p, version, snapshot=None):
        payload = {"markdown": "# P"}
        if snapshot is not None:
            payload["estimate_snapshot"] = snapshot
        a = Artifact(project_id=p.id, kind=ArtifactKind.proposal,
                     version=version, payload=payload)
        s.add(a)
        s.flush()
        return a

    def snap(low, working, high):
        return {"cost_low": low, "cost_working": working, "cost_high": high,
                "currency": "USD"}

    chain = ["lead", "qualified", "discovery", "proposal_draft", "internal_review"]

    def pre_sent(start_day):
        return [(st, JAN1 + timedelta(days=start_day + 2 * i))
                for i, st in enumerate(chain)]

    # A: sent 11 Jan, viewed, revised, re-sent 19 Jan, accepted 21, handover 23.
    a = deal("A", "handover", _d(1, 1),
             pre_sent(0) + [("sent", _d(1, 11)), ("viewed", _d(1, 12)),
                            ("revision", _d(1, 15)), ("internal_review", _d(1, 17)),
                            ("sent", _d(1, 19)), ("accepted", _d(1, 21)),
                            ("handover", _d(1, 23))],
             status=ProjectStatus.won, sent_at=_d(1, 11), last_sent_at=_d(1, 19),
             first_viewed_at=_d(1, 12), view_count=3, revision_count=1,
             accepted_at=_d(1, 21))
    proposal(a, 1, snap(8000, 9000, 10000))
    a_sent = proposal(a, 2, snap(9000, 10000, 11000))
    a.sent_proposal_artifact_id, a.sent_proposal_version = a_sent.id, 2
    # Later estimate must never reprice the sent deal.
    s.add(Artifact(project_id=a.id, kind=ArtifactKind.estimate, version=9,
                   payload={"cost_low": 99999, "cost_high": 99999, "currency": "USD"}))

    b = deal("B", "accepted", _d(1, 2),
             pre_sent(1) + [("sent", _d(1, 12)), ("viewed", _d(1, 14)),
                            ("accepted", _d(1, 22))],
             status=ProjectStatus.won, sent_at=_d(1, 12),
             first_viewed_at=_d(1, 14), view_count=1, accepted_at=_d(1, 22))
    b_sent = proposal(b, 1, snap(4000, 5000, 6000))
    b.sent_proposal_artifact_id = b_sent.id

    c = deal("C", "lost", _d(1, 3),
             pre_sent(2) + [("sent", _d(1, 13)), ("viewed", _d(1, 14)),
                            ("lost", _d(1, 18))],
             status=ProjectStatus.lost, sent_at=_d(1, 13),
             first_viewed_at=_d(1, 14), view_count=1, lost_at=_d(1, 18),
             lost_reason="budget")
    c_sent = proposal(c, 1, snap(2000, 3000, 4000))
    c.sent_proposal_artifact_id = c_sent.id

    d = deal("D", "revision", _d(1, 4),
             pre_sent(3) + [("sent", _d(2, 2)), ("viewed", _d(2, 3)),
                            ("revision", _d(2, 6))],
             status=ProjectStatus.sent, sent_at=_d(2, 2),
             first_viewed_at=_d(2, 3), view_count=2, revision_count=1)
    d_sent = proposal(d, 1, snap(10000, 12000, 14000))
    d.sent_proposal_artifact_id = d_sent.id

    deal("E", "lead", _d(2, 5), [("lead", _d(2, 5))])

    deal("F", "lost", _d(2, 6),
         [("lead", _d(2, 6)), ("qualified", _d(2, 8)),
          ("discovery", _d(2, 10)), ("lost", _d(2, 12))],
         status=ProjectStatus.lost, lost_at=_d(2, 12), lost_reason="no fit")

    g = deal("G", "accepted", _d(2, 7),
             [("lead", _d(2, 7)), ("qualified", _d(2, 9)), ("discovery", _d(2, 11)),
              ("proposal_draft", _d(2, 13)), ("internal_review", _d(2, 15)),
              ("sent", _d(2, 17)), ("accepted", _d(2, 27))],
             status=ProjectStatus.won, sent_at=_d(2, 17), accepted_at=_d(2, 27))
    g_sent = proposal(g, 1, snap(6000, 7000, 8000))
    g.sent_proposal_artifact_id = g_sent.id

    h = deal("H", "sent", _d(2, 8),
             [("lead", _d(2, 8)), ("qualified", _d(2, 10)), ("discovery", _d(2, 12)),
              ("proposal_draft", _d(2, 14)), ("internal_review", _d(2, 16)),
              ("sent", _d(2, 18))],
             status=ProjectStatus.sent, sent_at=_d(2, 18))
    h_sent = proposal(h, 1)  # no snapshot: unvalued, never priced later
    h.sent_proposal_artifact_id = h_sent.id
    s.add(Artifact(project_id=h.id, kind=ArtifactKind.estimate, version=1,
                   payload={"cost_low": 5555, "cost_high": 5555, "currency": "USD"}))

    s.commit()
    return s


def test_deal_unit_metrics_with_denominators():
    from app import analytics

    out = analytics.compute(_seed())
    assert out["projects_total"] == 8
    # Sent A B C D G H = 6 (F lost pre-send); viewed A B C D; accepted A B G;
    # lost C F; revised A D. Re-sends/repeat views/versions count once.
    assert out["funnel"] == {
        "proposals_created": 6, "proposal_versions": 7, "sent": 6,
        "viewed": 4, "accepted": 3, "rejected": 0, "lost": 2, "handover": 1,
    }
    m = out["metrics"]
    for metric in m.values():
        assert metric["definition_id"] and metric["definition"]
        assert {"numerator", "denominator", "open_excluded", "value"} <= set(metric)
    assert (m["win_rate"]["numerator"], m["win_rate"]["denominator"],
            m["win_rate"]["open_excluded"], m["win_rate"]["value"]) == (3, 5, 3, 0.6)
    assert (m["sent_to_accepted"]["numerator"], m["sent_to_accepted"]["denominator"],
            m["sent_to_accepted"]["open_excluded"],
            m["sent_to_accepted"]["value"]) == (3, 6, 2, 0.5)
    assert (m["view_rate"]["numerator"], m["view_rate"]["value"]) == (4, 0.6667)
    assert (m["revision_rate"]["numerator"], m["revision_rate"]["value"]) == (2, 0.3333)
    assert (m["proposal_to_sent"]["numerator"],
            m["proposal_to_sent"]["denominator"],
            m["proposal_to_sent"]["value"]) == (6, 6, 1.0)
    assert out["rates"]["win_rate"] == 0.6
    # A 10d, B 10d, G 10d.
    assert out["time_to_acceptance_days"]["median"] == 10.0
    assert out["time_to_acceptance_days"]["n"] == 3


def test_stage_conversion_and_time_in_stage():
    from app import analytics

    out = analytics.compute(_seed())
    assert out["reached_stage_deals"] == {
        "lead": 8, "qualified": 7, "discovery": 7, "proposal_draft": 6,
        "internal_review": 6, "sent": 6, "viewed": 4, "revision": 2,
        "accepted": 3, "rejected": 0, "lost": 2, "handover": 1,
    }
    conv = {(c["from_stage"], c["to_stage"]): c for c in out["stage_conversion"]}
    assert (conv[("lead", "qualified")]["numerator"],
            conv[("lead", "qualified")]["denominator"],
            conv[("lead", "qualified")]["open_excluded"],
            conv[("lead", "qualified")]["value"]) == (7, 8, 1, 0.875)
    assert conv[("discovery", "proposal_draft")]["value"] == 0.8571  # 6/7, F lost
    assert conv[("sent", "viewed")]["value"] == 0.6667
    assert conv[("sent", "viewed")]["open_excluded"] == 1  # H still open unviewed
    assert conv[("viewed", "accepted")]["value"] == 0.5    # A B of A B C D
    assert conv[("accepted", "handover")]["value"] == 0.3333

    tis = out["time_in_stage"]
    # Lead visits all 2d except E still open.
    assert (tis["lead"]["median_days"], tis["lead"]["completed_visits"],
            tis["lead"]["open_visits"]) == (2.0, 7, 1)
    # Sent completed visits: A 1+2, B 2, C 1, D 1, G 10 -> median 1.5; H open.
    assert (tis["sent"]["median_days"], tis["sent"]["completed_visits"],
            tis["sent"]["open_visits"]) == (1.5, 6, 1)
    # Viewed: A 3, B 8, C 4, D 3 -> median 3.5.
    assert tis["viewed"]["median_days"] == 3.5
    # Revision: A completed 2d, D still open.
    assert (tis["revision"]["median_days"], tis["revision"]["completed_visits"],
            tis["revision"]["open_visits"]) == (2.0, 1, 1)
    # Lost/handover are terminal: open visits only, no median.
    assert tis["lost"]["median_days"] is None and tis["lost"]["open_visits"] == 2
    assert tis["handover"]["open_visits"] == 1


def test_cohorts_by_sent_and_lead_month():
    from app import analytics

    out = analytics.compute(_seed())
    sent = {r["cohort"]: r for r in out["cohorts_by_sent_month"]}
    assert set(sent) == {"2026-01", "2026-02"}  # F/E never sent, no cohort
    jan = sent["2026-01"]  # A B C
    assert (jan["deals"], jan["sent"], jan["accepted"], jan["lost"],
            jan["open"]) == (3, 3, 2, 1, 0)
    assert jan["win_rate"]["value"] == 0.6667
    assert jan["sent_to_accepted"]["value"] == 0.6667
    feb = sent["2026-02"]  # D G H
    assert (feb["deals"], feb["sent"], feb["accepted"], feb["lost"],
            feb["open"]) == (3, 3, 1, 0, 2)
    assert feb["win_rate"]["value"] == 1.0  # 1/(1+0), open excluded
    assert feb["win_rate"]["open_excluded"] == 2
    assert feb["sent_to_accepted"]["value"] == 0.3333

    lead = {r["cohort"]: r for r in out["cohorts_by_lead_month"]}
    jan_lead = lead["2026-01"]  # A B C D
    assert (jan_lead["deals"], jan_lead["sent"], jan_lead["accepted"],
            jan_lead["lost"], jan_lead["open"]) == (4, 4, 2, 1, 1)
    assert jan_lead["win_rate"]["value"] == 0.6667
    assert jan_lead["sent_to_accepted"]["value"] == 0.5
    feb_lead = lead["2026-02"]  # E F G H
    assert (feb_lead["deals"], feb_lead["sent"], feb_lead["accepted"],
            feb_lead["lost"], feb_lead["open"]) == (4, 2, 1, 1, 2)
    assert feb_lead["win_rate"]["value"] == 0.5
    assert feb_lead["sent_to_accepted"]["value"] == 0.5


def test_sent_value_priced_from_sent_version_snapshot():
    from app import analytics

    out = analytics.compute(_seed())
    sv = out["sent_value"]
    # A 10000 (v2 snapshot, not 99999 later estimate) + B 5000 + C 3000
    # + D 12000 + G 7000 = 37000; H unvalued despite a 5555 estimate.
    assert sv["total"] == 37000 and sv["currency"] == "USD"
    assert (sv["numerator"], sv["denominator"],
            sv["unvalued_sent_deals"]) == (5, 6, 1)
    assert sv["by_currency"]["USD"] == {
        "deals": 5, "total": 37000, "low": 31000, "high": 43000}
    assert sv["definition_id"] == "sent_value" and sv["definition"]


def test_metric_dictionary_covers_every_metric():
    from app import analytics

    out = analytics.compute(_seed())
    dictionary = out["metric_dictionary"]
    for definition_id, metric in out["metrics"].items():
        assert dictionary[definition_id]["definition"] == metric["definition"]
    assert {"win_rate", "sent_to_accepted", "view_rate", "revision_rate",
            "proposal_to_sent", "stage_conversion", "sent_value",
            "time_in_stage", "time_to_acceptance"} <= set(dictionary)
