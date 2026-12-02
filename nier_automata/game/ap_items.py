"""Objets "AP Item" poses au sol a des emplacements predefinis.

Verifie en jeu (v1.04, 2026-11-23) :
- requestCreate(it0000) pose un objet ramassable (classe BehaviorSetItem) ;
- au ramassage, le jeu tire un contenu au hasard (0x7CA790) sauf si on detourne l'appel : la deviation
  envoie les objets marques ([obj+0x838] = 0x10000 | id) vers le chemin "donner l'objet id" (0x5EB597) ;
- l'objet donne est la Meteorite (688) dont le texte est renomme "AP Item" : le message de ramassage
  affiche "AP Item" ; le client retire ensuite l'objet de l'inventaire.
"""
from __future__ import annotations

from .spawner import near_addresses  # noqa: E402

import math
import struct
from typing import Optional

from ..data.phases import MENU_PHASES, is_prologue, phase_code


# L'AP Item est pose presque SUR le point de collecte du jeu. A 1,5 m a cote (avant), il tombait souvent dans le
# decor (caisse, rocher, hors de la zone jouable) et ne pouvait pas etre ramasse : signale par un testeur. Le point
# de collecte lui-meme est toujours atteignable ; 0,3 m suffit pour ne pas se confondre avec l'objet du jeu.
SPOT_OFFSET = 0.3


def spawn_allowed(phase: str) -> bool:
    return bool(phase) and phase not in MENU_PHASES and not is_prologue(phase) and "STG" not in phase
from .state import ClientState

CAVE_SITE_RVA = 0x5EB5B7       # mov edx,[rdi+0x838] ; mov rcx,rdi ; call 0x7CA790 (tirage au hasard)
DIRECT_GIVE_RVA = 0x5EB597     # chemin "donner l'objet [rdi+0x838]"
DROP_CALL_RVA = 0x7CA790
RETURN_RVA = 0x5EB5C5
SITE_ORIGINAL = bytes.fromhex("8b9738080000488bcf")
MARKER_FLAG = 0x10000
AP_MARKER_ITEM = 688           # (ancien marqueur, garde pour compatibilite)
PICKUP_CARRIER = 921           # "Sachet de qualité" (17 car.) : nom reecrit avec le contenu de l'AP Item
PICKUP_CARRIER_KEY = "ITEM_NAME_921"
AP_MARKER_NAME = "Météorite"
CONTENT_OFFSET = 0x838
IT0000 = 0x70000
SET_ITEM_VTABLE_RVA = 0xC79AE8  # BehaviorSetItem (it0000) ; la vtable change quand l'objet est detruit


def scan_ground_objects(mem) -> dict:
    """Objets ramassables poses par le jeu (hors AP Items) -> {objet: position}. Lit d'abord la seule zone
    memoire des entites (0,5 s, verifie en jeu), sinon toute la memoire."""
    import ctypes
    from ctypes import wintypes
    from .spawner import _MBI, entity_region
    k = mem._k
    k.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t]
    k.VirtualQueryEx.restype = ctypes.c_size_t
    vt = struct.pack("<Q", mem.base + SET_ITEM_VTABLE_RVA)

    def scan(base, size, out):
        try:
            data = mem.read(base, size)
        except OSError:
            return
        i = data.find(vt)
        while i != -1:
            if i % 8 == 0:
                o = base + i
                try:
                    if struct.unpack("<I", mem.read(o + CONTENT_OFFSET, 4))[0] < MARKER_FLAG:
                        out[o] = struct.unpack("<3f", mem.read(o + 0x50, 12))
                except OSError:
                    pass
            i = data.find(vt, i + 1)

    out: dict = {}
    region = entity_region(mem)
    if region:
        scan(*region, out)
        return out          # zone des entites lue : pas d'objet = rien (pas de parcours complet de 17 s)
    addr = 0
    while addr < 0x7FFFFFFFFFFF:
        mbi = _MBI()
        if not k.VirtualQueryEx(mem.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base, size = mbi.BaseAddress or 0, mbi.RegionSize
        if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x40) and size < 0x40000000:
            scan(base, size, out)
        addr = base + size
    return out


def find_game_items(mem) -> list[tuple[float, float, float]]:
    return list(scan_ground_objects(mem).values())


class GroundWatch:
    """Objets au sol autour du joueur (instantane rafraichi regulierement). picked_near() : un objet proche
    a-t-il disparu (ramasse) depuis l'instantane ? Sert a ne pas compter un ramassage comme un coffre."""

    def __init__(self, mem):
        self.mem = mem
        self.items: dict = {}

    def refresh(self) -> None:
        self.items = scan_ground_objects(self.mem)

    def picked_near(self, pos, radius: float = 8.0) -> bool:
        hit = False
        for o, p in list(self.items.items()):
            if math.dist(p, pos) <= radius and not object_alive(self.mem, o):
                hit = True
                self.items.pop(o, None)
        return hit


class SpotTracker:
    def __init__(self, state: ClientState, spots, radius: float = 150.0, allowed=None):
        """spots : [(etiquette, x, y, z)] ; allowed : indices retenus pour cette partie (None = tous)."""
        self.state = state
        self.spots = spots
        self.radius = radius
        self.allowed = None if allowed is None else frozenset(allowed)
        self._spawned: set[int] = set()

    def set_game_process(self, pid: int) -> None:
        """Un objet pose reste au sol tant que le processus du jeu vit : on s'en souvient (dans l'etat)
        pour ne pas le reposer si le client est relance."""
        if self.state.ap_spawned_pid != pid:
            self.state.ap_spawned_pid = pid
            self.state.ap_spawned_spots.clear()

    def to_spawn(self, phase: str, player_pos) -> list[int]:
        """Emplacements proches a poser. Le code de phase est une etape de l'histoire (la ville reste la meme
        d'une etape a l'autre) : pas de filtre par code, sauf prologue (autre carte), menus et vaisseau."""
        if not spawn_allowed(phase):
            return []
        return [i for i, (c, x, y, z) in enumerate(self.spots)
                if (self.allowed is None or i in self.allowed)
                and i not in self.state.ap_spots_collected and i not in self._spawned
                and i not in self.state.ap_spawned_spots
                and math.dist((x, y, z), player_pos) <= self.radius]

    def mark_spawned(self, i: int) -> None:
        self._spawned.add(i)
        self.state.ap_spawned_spots.add(i)

    def collected(self, i: int) -> None:
        self.state.ap_spots_collected.add(i)

    def forget(self, i: int) -> None:
        """Objet decharge sans ramassage : on pourra le reposer."""
        self._spawned.discard(i)
        self.state.ap_spawned_spots.discard(i)

    def reset_session(self) -> None:
        """Changement de zone : les objets non ramasses sont decharges par le jeu, on pourra les reposer."""
        self._spawned.clear()
        self.state.ap_spawned_spots.clear()


def pickup_text(me: int, receiver, item, receiver_name, lang: str = "fr") -> tuple[str, str]:
    """(prefixe du modele, nom d'objet) du message de ramassage d'un AP Item."""
    from .i18n import t
    if item is None or receiver is None:
        return "", "AP Item"
    if receiver == me:
        return t(lang, "for_you"), item
    return t(lang, "for", who=receiver_name), item


def nearest_spawned(spots, spawned: set, collected: set, pos, radius: float):
    best, best_d = None, radius
    for i in spawned - collected:
        _, x, y, z = spots[i]
        d = math.dist((x, y, z), pos)
        if d <= best_d:
            best, best_d = i, d
    return best


def nearest_object(objs: dict, pos_of, pos, radius: float):
    """objs : {objet: indice de spot}. Renvoie l'objet le plus proche (vraie position) dans le rayon."""
    best, best_d = None, radius
    for o in objs:
        p = pos_of(o)
        if p is None:
            continue
        d = math.dist(p, pos)
        if d <= best_d:
            best, best_d = o, d
    return best


def match_objects_to_spots(found: dict, spots, collected: set, max_dist: float) -> dict:
    """found : {objet: position}. Associe chaque AP Item deja au sol a l'emplacement le plus proche."""
    out = {}
    for o, p in found.items():
        best, best_d = None, max_dist
        for i, (_, x, y, z) in enumerate(spots):
            if i in collected:
                continue
            d = math.dist((x, y, z), p)
            if d <= best_d:
                best, best_d = i, d
        if best is not None:
            out[o] = best
    return out


def find_marked_objects(mem) -> dict:
    """AP Items deja au sol (objets it0000 portant le marqueur) -> {objet: position}."""
    import ctypes
    from ctypes import wintypes
    from .spawner import _MBI
    k = mem._k
    k.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t]
    k.VirtualQueryEx.restype = ctypes.c_size_t
    vt = mem.base + SET_ITEM_VTABLE_RVA
    fast = getattr(mem, "scan", None)                # mod recent : il cherche lui-meme, sans rapatrier la memoire
    hits = fast(struct.pack("<Q", vt), 8) if fast is not None else None
    if hits is not None:
        found = {}
        for o in hits:
            try:
                if struct.unpack("<I", mem.read(o + CONTENT_OFFSET, 4))[0] == MARKER_FLAG | PICKUP_CARRIER:
                    found[o] = struct.unpack("<3f", mem.read(o + 0x50, 12))
            except OSError:
                pass
        return found
    out, addr = {}, 0
    while addr < 0x7FFFFFFFFFFF:
        mbi = _MBI()
        if not k.VirtualQueryEx(mem.handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base, size = mbi.BaseAddress or 0, mbi.RegionSize
        if mbi.State == 0x1000 and mbi.Protect in (0x04, 0x40) and size < 0x40000000 and size % 8 == 0:
            try:
                # recherche par bytes.find : la boucle Python sur chaque mot de 8 octets prenait 18 s (37 s par le
                # mod) a chaque demarrage, pendant lesquelles le client ne posait ni ne detectait rien
                data, needle, i = mem.read(base, size), struct.pack("<Q", vt), 0
                while True:
                    i = data.find(needle, i)
                    if i < 0:
                        break
                    if i % 8 == 0 and i + CONTENT_OFFSET + 4 <= len(data)                             and struct.unpack_from("<I", data, i + CONTENT_OFFSET)[0] == MARKER_FLAG | PICKUP_CARRIER:
                        out[base + i] = struct.unpack_from("<3f", data, i + 0x50)
                    i += 8 - i % 8
            except OSError:
                pass
        addr = base + size
    return out


def object_alive(mem, obj: int) -> bool:
    try:
        return struct.unpack("<Q", mem.read(obj, 8))[0] == mem.base + SET_ITEM_VTABLE_RVA
    except OSError:
        return False


class PendingPickups:
    """Ramassages en attente de confirmation. L'objet au sol et le temoin dans l'inventaire ne changent pas
    forcement au meme tour (verifie en jeu : un ramassage a ete perdu ainsi) : on accepte les deux ordres,
    a `window` secondes pres. Sans temoin, l'objet a seulement ete decharge."""

    def __init__(self, window: float = 6.0):
        self.window = window
        self.pending: dict[int, float] = {}
        self.credit = None      # heure du dernier temoin pas encore attribue a un objet

    def update(self, gone: list[int], marker: bool, now: float) -> tuple[list[int], list[int]]:
        """Renvoie (emplacements ramasses, emplacements decharges sans ramassage)."""
        for i in gone:
            self.pending.setdefault(i, now)
        if marker:
            self.credit = now
        elif self.credit is not None and now - self.credit > self.window:
            self.credit = None
        if self.credit is not None and self.pending:
            picked = sorted(self.pending)
            self.pending.clear()
            self.credit = None
            return picked, []
        expired = sorted(i for i, t in self.pending.items() if now - t > self.window)
        for i in expired:
            del self.pending[i]
        return [], expired


def resolve_pickups(tracked: dict, obj_of, marker_received: bool) -> list[int]:
    """tracked : {fiche: indice de spot}. Un spot est ramasse si son objet a disparu ET qu'un marqueur
    est arrive dans l'inventaire (sinon l'objet a juste ete decharge en quittant la zone)."""
    if not marker_received:
        return []
    return [i for w, i in tracked.items() if not obj_of(w)]


def cave_bytes(cave: int, base: int, call_rel_original: bytes) -> bytes:
    """Code de la deviation (voir docstring du module)."""
    def rel(src_next, dst):
        return struct.pack("<i", dst - src_next)
    c = bytearray()
    c += b"\x81\xBF\x38\x08\x00\x00" + struct.pack("<I", MARKER_FLAG)   # cmp dword [rdi+0x838], 0x10000
    jb = len(c); c += b"\x72\x00"                                        # jb -> tirage normal
    c += b"\x81\xA7\x38\x08\x00\x00\xFF\xFF\x00\x00"                     # and dword [rdi+0x838], 0xFFFF
    c += b"\xE9" + rel(cave + len(c) + 5, base + DIRECT_GIVE_RVA)        # jmp chemin direct
    c[jb + 1] = len(c) - (jb + 2)
    c += SITE_ORIGINAL                                                   # mov edx,[rdi+0x838] ; mov rcx,rdi
    c += b"\xE8" + rel(cave + len(c) + 5, base + DROP_CALL_RVA)          # call tirage
    c += b"\xE9" + rel(cave + len(c) + 5, base + RETURN_RVA)             # retour
    return bytes(c)


def install(mem) -> bool:
    """Installe la deviation (une fois par processus) et renomme le texte de l'objet marqueur."""
    import ctypes
    from ctypes import wintypes
    site = mem.base + CAVE_SITE_RVA
    cur = mem.read(site, 5)
    if cur[0] == 0xE9:
        return True  # deja installee
    if mem.read(site, 9) != SITE_ORIGINAL:
        return False  # version inattendue : ne rien toucher
    k = mem._k
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1F0FFF, False, mem.pid)
    k.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    k.VirtualAllocEx.restype = ctypes.c_void_p
    cave: Optional[int] = None
    for near in near_addresses(mem.base):
        cave = k.VirtualAllocEx(h, ctypes.c_void_p(near), 0x1000, 0x3000, 0x40)
        if cave:
            break
    k.CloseHandle(h)
    if not cave:
        return False
    mem.write(cave, cave_bytes(cave, mem.base, b""))
    mem.write_code(site, b"\xE9" + struct.pack("<i", cave - (site + 5)) + b"\x90" * 4)
    rename_marker(mem)
    return True


def rename_marker(mem) -> int:
    """Remplace le nom UTF-16 de l'objet marqueur par "AP Item" (message de ramassage)."""
    from .notify import _scan
    pat = AP_MARKER_NAME.encode("utf-16-le")
    new = ("AP Item".encode("utf-16-le") + b"\0\0").ljust(len(pat), b"\0")
    # par la recherche commune : avec le mod recent elle se fait dans le jeu (0,5 s) ; la lecture de toute la
    # memoire faite ici prenait 20 s au demarrage du client
    n = 0
    for a in _scan(mem, [pat + b"\0\0"])[pat + b"\0\0"]:
        try:
            mem.write(a, new)
            n += 1
        except OSError:
            pass
    return n


def spawn_ap_item(mem, pos) -> int:
    """Pose un objet AP. Renvoie la fiche de travail (objet en [fiche+0x60])."""
    import time
    from .spawner import MANAGER_RVA, REQUEST_CREATE_RVA, alloc, remote_call, set_info_bytes
    buf = alloc(mem, set_info_bytes(pos) + b"\0" * 0x70 + b"it0000\0")
    work = remote_call(mem, mem.base + REQUEST_CREATE_RVA, mem.base + MANAGER_RVA, buf + 0x100, IT0000, buf)
    for _ in range(20):
        obj = struct.unpack("<Q", mem.read(work + 0x60, 8))[0] if work else 0
        if obj:
            mem.write(obj + CONTENT_OFFSET, struct.pack("<I", MARKER_FLAG | PICKUP_CARRIER))
            return obj
        time.sleep(0.05)
    return 0
