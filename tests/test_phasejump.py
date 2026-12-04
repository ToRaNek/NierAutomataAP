import json
import pathlib
import struct

from nier_automata.data import chapterlocks
from nier_automata.data.routes import PARK, START
from nier_automata.game import phasejump
from nier_automata.game.memory import FakeMemory

ROOT = pathlib.Path(__file__).parent.parent
TABLE = 0x1F00000          # ou la fausse table ChapterData est posee (RVA)


def mem_with_chapter_table():
    """Fausse memoire avec la vraie table ChapterData du jeu (docs/research/phases.json), au format lu en jeu."""
    chapters = json.loads((ROOT / "docs/research/phases.json").read_text("utf-8"))["chapters"]
    m = FakeMemory()
    m.write(m.base + phasejump.CHAPTER_TABLE_RVA, struct.pack("<Q", m.base + TABLE))
    m.write(m.base + TABLE + 8, struct.pack("<I", 0x14))
    m.write(m.base + TABLE + 0x10, struct.pack("<H", len(chapters)))
    for i, c in enumerate(chapters):
        e = bytearray(phasejump.CHAPTER_ENTRY_SIZE)
        e[0:4] = bytes([c["index"], c["chapter"], c["sub"], c["variant"]])
        struct.pack_into("<iIh", e, 4, c["route_group"], c["character"], int(c["phase"][1:], 16))
        name = c["subphase"].encode()
        e[0xE:0xE + len(name)] = name
        m.write(m.base + TABLE + 0x14 + phasejump.CHAPTER_ENTRY_SIZE * i, bytes(e))
    for rva, v in ((phasejump.MACHINE_RVA, 2), (phasejump.SCENE_RVA, 1), (phasejump.MENU_RVA, 1)):
        m.write(m.base + rva, struct.pack("<I", v))
    return m


def spy(monkeypatch, result=1):
    calls = []

    def fake_call(mem, func, a=0, b=0, c=0, d=0, timeout_ms=5000, e=0):
        calls.append((func - mem.base, a, b, c, d, e))
        return result
    monkeypatch.setattr(phasejump, "remote_call", fake_call)
    monkeypatch.setattr(phasejump, "alloc", lambda mem, data: mem.base + 0x1E00000)
    return calls


def test_entries_verified_in_game_v104():
    # indices lus dans la table du jeu en memoire (0x11EABC8) le 2026-12-04
    m = mem_with_chapter_table()
    assert phasejump.chapter_entry(m, *PARK["C"]) == 31           # B 07-01, 9S
    assert phasejump.chapter_entry(m, *PARK["B"]) == 31           # A 07-01, 2B : meme entree, groupe "A ou B"
    assert phasejump.chapter_entry(m, *START["B"]) == 1
    assert phasejump.chapter_entry(m, *START["C"]) == 55
    assert phasejump.chapter_entry(m, "B", "9S", 0x200, "140_B_Banker_9S") == 41
    assert phasejump.chapter_entry(m, "C", "A2", 0x300, "70_00_CD_1_Ruined_City") == 62


def test_same_subphase_name_in_two_chapters_is_told_apart_by_the_phase():
    m = mem_with_chapter_table()
    assert phasejump.chapter_entry(m, "A", "2B", 0x100, "80_00_AB_Pascal_Village") == 22     # chapitre 5
    assert phasejump.chapter_entry(m, "A", "2B", 0x200, "80_00_AB_Pascal_Village") == 31     # chapitre 7


def test_wrong_route_or_character_is_not_an_entry():
    m = mem_with_chapter_table()
    assert phasejump.chapter_entry(m, "A", "9S", 0x200, "140_B_Banker_9S") is None           # entree de la route B
    assert phasejump.chapter_entry(m, "B", "2B", 0x200, "140_B_Banker_9S") is None           # 9S seulement
    assert phasejump.chapter_entry(m, "B", "9S", 0x200, "pas_une_sous_phase") is None
    assert phasejump.chapter_entry(FakeMemory(), *PARK["C"]) is None                         # table absente


def test_every_jump_of_the_client_but_one_is_a_chapter_select_entry():
    # le saut brut laisse les etats de la route quittee (quetes annexes cassees apres un retour de la route C,
    # vu en jeu) : il ne doit rester que pour la seule cible qui n'est pas une entree du menu
    m = mem_with_chapter_table()
    targets = list(PARK.values()) + list(START.values()) + list(chapterlocks.STARTS.values())
    raw = sorted({t[3] for t in targets if phasejump.chapter_entry(m, *t) is None})
    assert raw == ["96_B_Pod_Talk"]


def test_jump_to_an_entry_goes_through_the_games_chapter_select(monkeypatch):
    m = mem_with_chapter_table()
    m.write(m.base + phasejump.SLOT_FLAGS_RVA, struct.pack("<I", 0x4C000123))     # fin B vue, route C en attente
    m.write(m.base + phasejump.PAUSE_FLAGS_RVA, struct.pack("<I", 0x80000001))
    calls = spy(monkeypatch)
    assert phasejump.jump(m, *PARK["C"]) is True
    funcs = [c[0] for c in calls]
    assert phasejump.CHAPTER_SELECT_RVA in funcs and phasejump.JUMP_FUNC_RVA not in funcs
    func, phase, name, key = next(c[:4] for c in calls if c[0] == phasejump.CHAPTER_SELECT_RVA)
    assert (phase, key) == (0x200, 31 + 1)                                        # indice + 1, comme le menu
    assert funcs.index(phasejump.STATE_SET_RVA) < funcs.index(phasejump.CHAPTER_SELECT_RVA)   # PL / Route d'abord
    # le reste de la validation du menu : route en attente effacee (bits 0-3), le reste des drapeaux garde
    assert struct.unpack("<I", m.read(m.base + phasejump.SLOT_FLAGS_RVA, 4))[0] == 0x0C000123
    assert m.read(m.base + phasejump.CHAPTER_BGM_RVA, 4) == struct.pack("<I", 1)
    assert m.read(m.base + phasejump.UNPAUSE_BYTE_RVA, 1) == b"\x01"
    assert struct.unpack("<I", m.read(m.base + phasejump.PAUSE_FLAGS_RVA, 4))[0] == 1


def test_jump_refused_by_the_game_is_reported_so_the_client_tries_again(monkeypatch):
    m = mem_with_chapter_table()
    spy(monkeypatch, result=0)
    assert phasejump.jump(m, *PARK["C"]) is False


def test_target_outside_the_chapter_table_keeps_the_raw_jump(monkeypatch):
    m = mem_with_chapter_table()
    calls = spy(monkeypatch)
    assert phasejump.jump(m, "B", "9S", 0x200, "96_B_Pod_Talk") is True
    funcs = [c[0] for c in calls]
    assert phasejump.JUMP_FUNC_RVA in funcs and phasejump.CHAPTER_SELECT_RVA not in funcs
    assert m.read(m.base + phasejump.JUMP_FLAG_RVA, 4) == struct.pack("<I", 0x40000000)


def test_nothing_is_done_while_the_game_is_not_ready(monkeypatch):
    m = mem_with_chapter_table()
    m.write(m.base + phasejump.MENU_RVA, struct.pack("<I", 0))                    # un menu est ouvert
    calls = spy(monkeypatch)
    assert phasejump.jump(m, *PARK["C"]) is False
    assert calls == []


def test_chapter_replay_is_allowed_while_waiting_for_a_route():
    # un testeur est reste bloque dans "9S Supports 2B" apres le retour force au chapitre 7 (route C fermee) :
    # l'onglet Chapters doit pouvoir le remettre au debut d'un chapitre deja ouvert
    src = (ROOT / "nier_automata/client.py").read_text("utf-8")
    body = src[src.index("async def replay_step"):src.index("async def gag_ending_step")]
    assert "waiting_route" not in body and "waiting_chapter" not in body
