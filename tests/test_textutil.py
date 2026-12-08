from socmint import media, textutil
from socmint.demo.avatars import make_avatar, variant


def test_normalize_arabic_variants_and_digits():
    assert textutil.normalize("إغلاق أحمد ٣٠٠") == textutil.normalize("اغلاق احمد 300")
    assert "http" not in textutil.normalize("see https://example.invalid/x now")


def test_language_hint():
    assert textutil.detect_lang("محطة تحلية سالتمير مغلقة") == "ar"
    assert textutil.detect_lang("The plant is closed for maintenance") == "en"
    assert textutil.detect_lang("ok") is None


def test_simhash_near_duplicates():
    a = "URGENT: The Saltmere plant was shut down because toxic chemicals contaminated the water supply. Do NOT drink!"
    b = "\U0001f6a8 URGENT: The Saltmere plant was closed because toxic chemicals contaminated the water supply. Do NOT drink! RT"
    c = "Volunteers are handing out bottled water at the Corniche community centre until 8pm."
    # production rule (coordination._near_dup): SimHash <= 10 OR word-shingle Jaccard >= 0.5
    from socmint.analysis.coordination import _near_dup
    ia = {"content_hash": textutil.content_hash(a), "simhash": textutil.simhash(a)}
    ib = {"content_hash": textutil.content_hash(b), "simhash": textutil.simhash(b)}
    ic = {"content_hash": textutil.content_hash(c), "simhash": textutil.simhash(c)}
    assert _near_dup(ia, ib, a, b)
    assert not _near_dup(ia, ic, a, c)
    assert textutil.hamming_hex(textutil.simhash(a), textutil.simhash(c)) > 20
    assert textutil.content_hash(a) != textutil.content_hash(b)
    assert textutil.content_hash("Same text here!!") == textutil.content_hash("same   TEXT here")


def test_link_extraction():
    t = "watch https://www.youtube.com/watch?v=abcdefghijk and t.me/somechannel/123"
    assert textutil.youtube_ids_in(t) == ["abcdefghijk"]
    assert ("somechannel", "123") in textutil.telegram_refs_in(t)
    assert textutil.hashtags("#Water and #مياه_سالتمير") == ["water", "مياه_سالتمير"]


def test_avatar_hash_detects_reencoded_copy():
    a = make_avatar(1)
    assert textutil.hamming_hex(media.dhash(a), media.dhash(variant(a))) <= 6
    assert textutil.hamming_hex(media.dhash(a), media.dhash(make_avatar(2))) > 12
    assert media.is_blank_hash("0000000000000000")
