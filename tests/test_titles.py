import pytest

from socmint.analysis.narratives import clean_title


@pytest.mark.parametrize("raw, clean", [
    ("Reports that Huang resigned as CEO", "Huang resigned as CEO"),
    ("YouTube comments claim Huang is a spy for China", "Huang is a spy for China"),
    ("Comments accuse Jensen Huang of being a Chinese spy", "Jensen Huang is accused of being a Chinese spy"),
    ("Commenters dismiss the spy allegations as baseless", "the spy allegations dismissed as baseless"),
    ("Commenters express admiration and support for Jensen Huang", "Admiration and support for Jensen Huang"),
    ("Commenters predict Nvidia stock collapse", "Predictions of Nvidia stock collapse"),
    ("Commenters joke Jensen Huang took leave to play games", "Jokes that Jensen Huang took leave to play games"),
    ("Commenters speculate about Alice Huang's alleged role", "Speculation about Alice Huang's alleged role"),
    ("Posts repeat claim Jensen Huang promised never to cheat again", "Jensen Huang promised never to cheat again"),
    ("Taiwanese posts detail the congressional testimony", "Details of the congressional testimony"),
    ("Commenters demand Huang's return and criticize Rep. Khanna", "Demands for Huang's return and criticism of Rep. Khanna"),
    ("Commenters focus on the woman's appearance", "Focus on the woman's appearance"),
    ("Videos trace Jensen Huang's rise from restaurant worker", "Jensen Huang's rise from restaurant worker"),
])
def test_speaker_led_titles_become_clean_sentences(raw, clean):
    assert clean_title(raw) == clean


@pytest.mark.parametrize("title", [
    "Nvidia posts record revenue in third quarter",
    "WSJ reports Jensen Huang told an executive he hoped they would die",
    "Nvidia board unanimously reinstates Jensen Huang as CEO",
    "“Huang is a spy”",
])
def test_clean_titles_are_left_alone(title):
    assert clean_title(title) == title


def _claim(cid, verdict, stance=None, text="X is a spy"):
    return {"id": cid, "text": text, "verdict": verdict, "check_worthy": 1, "explanation": "", "evidence": [],
            "item_ids": [], "confidence_label": "Low", "narrative_stance": stance}


def test_narrative_questioning_a_misleading_claim_is_pushback():
    from socmint.analysis.assessment import narrative_assessment
    a = narrative_assessment([_claim(1, "Potentially Misleading", "questions")])
    assert a["bucket"] == "pushback"
    assert narrative_assessment([_claim(1, "Potentially Misleading", "asserts")])["bucket"] == "misleading"


def test_title_fallback_only_for_false_or_misleading_claims():
    from socmint.analysis.assessment import narrative_assessment
    t = "Demands for evidence for the spy allegations"
    assert narrative_assessment([_claim(1, "Potentially Misleading")], None, t)["bucket"] == "pushback"
    # a skeptical-sounding title never turns a Supported claim into "disputes credible reporting"
    assert narrative_assessment([_claim(1, "Supported")], None, "Officials say no evidence of the plot")["bucket"] == "supported"


def test_questioning_a_supported_claim_keeps_its_verdict():
    from socmint.analysis.assessment import narrative_assessment
    a = narrative_assessment([_claim(1, "Supported", "questions", "The board reinstated X")])
    assert a["bucket"] == "supported"


def test_sceptical_title_beats_reports_but_not_asserts():
    from socmint.analysis.assessment import narrative_assessment
    t = "Demands for evidence for the spy allegations"
    assert narrative_assessment([_claim(1, "Potentially Misleading", "reports")], None, t)["bucket"] == "pushback"
    assert narrative_assessment([_claim(1, "Potentially Misleading", "asserts")], None, t)["bucket"] == "misleading"
