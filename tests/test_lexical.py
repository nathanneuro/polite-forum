from polite_forum import lexical


def test_deobfuscation_undoes_tricks_and_reports_them():
    cases = {
        "you are an 1d10t": "idiot",
        "join my t e l e g r a m": "telegram",
        "what a m\u043er\u043en": "moron",  # Cyrillic o
        "𝐢𝐝𝐢𝐨𝐭": "idiot",
        "ĭ̷̧d̵̡̛i̸̢o̶̤t̸̗": "idiot",
    }
    for raw, word in cases.items():
        d = lexical.deobfuscate(raw)
        assert word in d.text.lower(), (raw, d.text)
        assert d.notes, raw
    zw = lexical.deobfuscate("buy f\u200bo\u200bl\u200blowers")
    assert "followers" in zw.text and zw.notes


def test_deobfuscation_leaves_ordinary_text_alone():
    for raw in ["f*ck this is fast", "Q3 results: 2x faster, p95 10ms", "v1.5 is out", "Café crème, señor", "I <3 this"]:
        d = lexical.deobfuscate(raw)
        assert d.text == raw and d.notes == [], (raw, d)


def test_reactions():
    assert lexical.reaction_for(lexical.emoji_only("🔥🔥💯")) == "🔥"
    assert lexical.reaction_for(lexical.emoji_only("👍🏽")) == "👍"
    assert lexical.emoji_only("lol 🔥") is None
    assert lexical.STOCK_PHRASES[lexical.normalize("This 👆")] == "👍"
    assert lexical.normalize("Thanks for sharing!!!") in lexical.STOCK_PHRASES


def test_language_guess():
    assert lexical.looks_english("I think the data says otherwise")
    assert not lexical.looks_english("Estoy de acuerdo con el autor, pero los datos no lo muestran")
    assert not lexical.looks_english("配達トラックはどこに停まるの？")


def test_spam_signals_and_similarity():
    assert len(lexical.spam_signals("Get hosting at fastsqlhost.io, use code DEV30 for 30% off!")) >= 3
    assert lexical.spam_signals("I benchmarked this on my laptop") == []
    others = {"a": "Did you enable WAL mode? Readers block on the writer.", "b": "Litestream restores take a minute."}
    assert lexical.near_copy("did you enable WAL mode?? readers block on the writer", others) == "a"
    assert lexical.near_copy("Did you try WAL?", others) is None
    assert lexical.similar("is WAL mode enabled, or do readers block?", others)[0] == "a"
