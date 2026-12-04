"""Saut de chapitre fait par le client (routes et chapitres verrouilles, onglet Chapters).

Quand la cible est une entree du menu Chapter Select du jeu (table ChapterData), le client appelle la fonction de
ce menu : le jeu remet lui-meme ses etats d'histoire et de quetes a ceux du chapitre (docs/research/phase_jump.md,
option A). Un saut de phase brut (option B) ne le fait pas : apres un retour de la route C vers la route B il
laissait toutes les quetes annexes cassees et des etats de la route C (vu en jeu). Il ne sert plus que pour les
rares cibles absentes de la table."""
from __future__ import annotations

import struct
import zlib

from .spawner import alloc, remote_call

MACHINE_RVA = 0xF64A9C        # 2 = jeu en cours
SCENE_RVA = 0x102A368         # 1 = scene prete
MENU_RVA = 0x11EAC2C          # 1 = aucun menu ouvert
JUMP_FUNC_RVA = 0x761460
JUMP_MANAGER_RVA = 0x102A360
JUMP_FLAG_RVA = 0x14958B0
STATE_FIND_RVA, STATE_TABLE_RVA = 0x150E70, 0xF8C4E0
STATE_SET_RVA, STATE_LIST_RVA = 0x354B20, 0xFC2680
STATE_RELEASE_RVA = 0x150C60
CHAPTER_TABLE_RVA = 0x11EABC8     # pointeur vers ChapterData : +8 u32 offset des entrees, +0x10 u16 nombre
CHAPTER_ENTRY_SIZE = 0x50         # +0 u8 indice, +4 i32 groupe de route, +8 u32 personnages, +0xC i16 phase, +0xE nom
CHAPTER_SELECT_RVA = 0x9C6340     # (phase, nom, indice + 1) -> 1 si le saut est lance
SLOT_FLAGS_RVA = 0x14957D8        # bits 0-3 (poids fort) : fin vue, route suivante en attente
CHAPTER_BGM_RVA = 0xF64040
UNPAUSE_BYTE_RVA, PAUSE_FLAGS_RVA = 0x1006A04, 0x1029B00
_CHARACTER_BIT = {"2B": 1, "9S": 2, "A2": 4}
_GROUP_ROUTE = {0: "A", 1: "B", 3: "C"}        # 2 = A avec 2B, B avec 9S


def _u32(mem, rva: int) -> int:
    return struct.unpack("<I", mem.read(mem.base + rva, 4))[0]


def ready(mem) -> bool:
    """Un saut lance pendant une pause, un menu ou une transition bloque le jeu (vu en jeu) : on attend."""
    try:
        return _u32(mem, MACHINE_RVA) == 2 and _u32(mem, SCENE_RVA) == 1 and _u32(mem, MENU_RVA) == 1
    except OSError:
        return False


def set_scene_state(mem, name: str) -> None:
    raw = name.encode()
    buf = alloc(mem, raw + bytes(0x100 - len(raw)))
    tmp = buf + 0x80
    rec = remote_call(mem, mem.base + STATE_FIND_RVA, mem.base + STATE_TABLE_RVA, zlib.crc32(raw), buf, len(raw))
    mem.write(tmp, struct.pack("<Q", rec))
    remote_call(mem, mem.base + STATE_SET_RVA, mem.base + STATE_LIST_RVA, tmp)
    remote_call(mem, mem.base + STATE_RELEASE_RVA, tmp)


def chapter_entry(mem, route: str, character: str, phase: int, sub: str):
    """Indice de l'entree Chapter Select qui commence a cette sous-phase pour cette route et ce personnage,
    None s'il n'y en a pas (ou si la table est illisible)."""
    try:
        table = struct.unpack("<Q", mem.read(mem.base + CHAPTER_TABLE_RVA, 8))[0]
        if not table:
            return None
        first = struct.unpack("<I", mem.read(table + 8, 4))[0]
        count = struct.unpack("<H", mem.read(table + 0x10, 2))[0]
        if not 0 < count <= 0x200:
            return None
        raw = mem.read(table + first, CHAPTER_ENTRY_SIZE * count)
    except OSError:
        return None
    bit, want = _CHARACTER_BIT.get(character, 0), sub.encode()
    for i in range(count):
        e = raw[i * CHAPTER_ENTRY_SIZE:(i + 1) * CHAPTER_ENTRY_SIZE]
        group, mask = struct.unpack_from("<iI", e, 4)
        if struct.unpack_from("<h", e, 0xC)[0] != phase or e[0xE:].split(bytes(1))[0] != want or not mask & bit:
            continue
        if _GROUP_ROUTE.get(group, "A" if character == "2B" else "B") == route:
            return e[0]
    return None


def jump(mem, route: str, character: str, phase: int, sub: str) -> bool:
    """Pose la route et le personnage puis lance le saut. False si le jeu n'est pas pret ou refuse."""
    if not ready(mem):
        return False
    entry = chapter_entry(mem, route, character, phase, sub)
    set_scene_state(mem, f"PL/{character}")
    set_scene_state(mem, f"Route/{route}")
    name = alloc(mem, sub.encode() + bytes(0x40 - len(sub)))
    if entry is None:                 # pas une entree du menu : saut de phase brut
        mem.write(mem.base + JUMP_FLAG_RVA, struct.pack("<I", 0x40000000))
        remote_call(mem, mem.base + JUMP_FUNC_RVA, mem.base + JUMP_MANAGER_RVA, phase, name, 1, e=0)
        return True
    # meme suite que la validation d'un chapitre dans le menu du jeu (0x95D210)
    mem.write(mem.base + SLOT_FLAGS_RVA, struct.pack("<I", _u32(mem, SLOT_FLAGS_RVA) & 0x0FFFFFFF))
    mem.write(mem.base + CHAPTER_BGM_RVA, struct.pack("<I", 1))
    started = remote_call(mem, mem.base + CHAPTER_SELECT_RVA, phase, name, entry + 1) & 0xFFFFFFFF
    if not started:
        return False
    mem.write(mem.base + UNPAUSE_BYTE_RVA, bytes([1]))
    mem.write(mem.base + PAUSE_FLAGS_RVA, struct.pack("<I", _u32(mem, PAUSE_FLAGS_RVA) & 0x7FFFFFFF))
    return True
