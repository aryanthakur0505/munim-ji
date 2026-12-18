"""The Hindi voice should get Devanagari only: English letters made it pause mid-reply."""
import re

from app.speech import for_hindi_voice, spell_in_devanagari


def test_real_replies_have_no_english_letters_left():
    replies = [
        "लिख दिया। Raju bhaiya का अब कुल ₹240 बाकी है।",
        "Sharma ji के लिए WhatsApp रिमाइंडर तैयार है, स्क्रीन पर दिए गए बटन से भेज दीजिए।",
        "Verma ji नए ग्राहक हैं, ₹50 उधार, दूध — सही है?",
        "Sharma aunty के लिए रिमाइंडर तैयार है।",
    ]
    for reply in replies:
        spoken = for_hindi_voice(reply)
        assert not re.search(r"[A-Za-z]", spoken), spoken


def test_known_words_and_names():
    assert for_hindi_voice("लिख दिया। Raju bhaiya का अब कुल ₹240 बाकी है।") == \
        "लिख दिया। राजू भैया का अब कुल ₹240 बाकी है।"
    assert for_hindi_voice("Sharma aunty, ₹40") == "शर्मा आंटी, ₹40"
    assert for_hindi_voice("WhatsApp") == "व्हाट्सऐप"


def test_rules_spell_other_names():
    assert spell_in_devanagari("Pooja") == "पूजा"
    assert spell_in_devanagari("Mohan") == "मोहन"
    assert spell_in_devanagari("Priya") == "प्रिया"
    assert spell_in_devanagari("Ramesh") == "रमेश"
    assert spell_in_devanagari("Pinki") == "पिन्की"
    assert spell_in_devanagari("Anil") == "अनिल"


def test_devanagari_numbers_and_symbols_unchanged():
    text = "शर्मा जी का ₹470 बाकी है।"
    assert for_hindi_voice(text) == text
