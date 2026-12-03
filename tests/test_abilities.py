from nier_automata.data.abilities import ABILITY_PATCHES
from nier_automata.game.abilities import AbilityLock
from nier_automata.game.memory import FakeMemory

DJ, DJ2 = ABILITY_PATCHES["Double Jump"]
AD, = ABILITY_PATCHES["Air Dash"]


def mem_with_originals():
    m = FakeMemory()
    for patches in ABILITY_PATCHES.values():
        for p in patches:
            m.write(m.base + p.rva, p.original)
    return m


def test_patches_verified_in_game_v104():
    assert (DJ.rva, DJ.original, DJ.locked) == (0x47E357, b"\x02", b"\x01")
    assert AD.rva == 0x47E47D and len(AD.original) == 30
    assert AD.original[6:12] == bytes.fromhex("0f8562020000")         # l'ancien point de blocage, dans le bloc


def test_locks_abilities_not_received():
    m = mem_with_originals()
    AbilityLock(m, randomized={"Double Jump", "Air Dash"}).sync(received=set())
    assert m.read(m.base + DJ.rva, 1) == DJ.locked
    assert m.read(m.base + DJ2.rva, 1) == DJ2.locked
    assert m.read(m.base + AD.rva, len(AD.original)) == AD.locked


def test_unlocks_when_received():
    m = mem_with_originals()
    lock = AbilityLock(m, randomized={"Double Jump", "Air Dash"})
    lock.sync(received=set())
    lock.sync(received={"Double Jump"})
    assert m.read(m.base + DJ.rva, 1) == DJ.original
    assert m.read(m.base + AD.rva, len(AD.original)) == AD.locked


def test_not_randomized_never_touched():
    m = mem_with_originals()
    AbilityLock(m, randomized={"Air Dash"}).sync(received=set())
    assert m.read(m.base + DJ.rva, 1) == DJ.original


def test_unexpected_bytes_not_overwritten():
    m = mem_with_originals()
    odd = b"\xcc" * 6 + AD.original[6:]       # octets inattendus : autre version / autre mod, ne pas ecrire
    m.write(m.base + AD.rva, odd)
    AbilityLock(m, randomized={"Air Dash"}).sync(received=set())
    assert m.read(m.base + AD.rva, len(AD.original)) == odd


def test_unlock_all_restores_originals():
    m = mem_with_originals()
    lock = AbilityLock(m, randomized={"Double Jump", "Air Dash"})
    lock.sync(received=set())
    lock.unlock_all()
    assert m.read(m.base + DJ.rva, 1) == DJ.original
    assert m.read(m.base + AD.rva, len(AD.original)) == AD.original


def test_evade_patch_verified_in_game_v104():
    ev, = ABILITY_PATCHES["Evade"]
    # debut du bloc "passer en etat esquive 0x12" -> jmp vers "aucune action" (bloque esquive sol/air + sprint)
    assert (ev.rva, ev.original, ev.locked) == (0x47E6BB, bytes.fromhex("488b"), bytes.fromhex("eb2e"))


def mem_with_evade():
    m = mem_with_originals()
    return m


def block(m):
    from nier_automata.data.abilities import EVADE_BLOCK, EVADE_BLOCK_RVA
    cur = m.read(m.base + EVADE_BLOCK_RVA, 30)
    return next(k for k, v in EVADE_BLOCK.items() if v == cur)


def test_ground_evade_is_blocked_by_the_game_code_not_by_polling():
    # un speedrunner : "With Ground Evade not available to me yet, I was able to Pod Spin and semi-consistently
    # still be able to use Ground Evade after". Le client posait le blocage selon un etat "au sol" relu de temps en
    # temps. Le bloc teste maintenant lui-meme [rbx+0x14A4] : l'etat lu par le client ne change plus rien.
    from nier_automata.data.abilities import EVADE_BLOCK, EVADE_BLOCK_RVA
    ev, = ABILITY_PATCHES["Evade"]
    for grounded in (True, False, None):
        m = mem_with_evade()
        AbilityLock(m, randomized={"Ground Evade"}).sync(received=set(), grounded=grounded)
        assert block(m) == (True, False) and m.read(m.base + ev.rva, 2) == ev.original
    g = EVADE_BLOCK[(True, False)]
    assert len(g) == 30 and {len(v) for v in EVADE_BLOCK.values()} == {30}
    assert g[:6] == bytes.fromhex("3983a4140000")                                   # cmp [rbx+0x14A4], eax (= 0)
    for at in (6, 18):                                                              # au sol / deja utilisee -> rien
        assert g[at:at + 2] == b"\x0f\x85"
        assert EVADE_BLOCK_RVA + at + 6 + int.from_bytes(g[at + 2:at + 6], "little") == 0x47E6EB
    assert g[12:18] == bytes.fromhex("3983980a0100") and g[24:] == bytes.fromhex("ff83980a0100")   # inc = 0 -> 1
    both = EVADE_BLOCK[(True, True)]
    assert both[0] == 0xE9 and EVADE_BLOCK_RVA + 5 + int.from_bytes(both[1:5], "little") == 0x47E6EB
    assert set(both[5:]) == {0x90}


def test_ground_evade_and_air_dash_share_one_block():
    m = mem_with_evade()
    lock = AbilityLock(m, randomized={"Ground Evade", "Air Dash"})
    lock.sync(received=set())
    assert block(m) == (True, True)
    lock.sync(received={"Air Dash"})
    assert block(m) == (True, False)
    lock.sync(received={"Ground Evade"})
    assert block(m) == (False, True)
    lock.sync(received={"Ground Evade", "Air Dash"})
    assert block(m) == (False, False)
    lock.sync(received=set())
    lock.sync(received=set(), allowed=False)
    assert block(m) == (False, False)


def test_ground_evade_received_never_locked():
    m = mem_with_evade()
    ev, = ABILITY_PATCHES["Evade"]
    AbilityLock(m, randomized={"Ground Evade"}).sync(received={"Ground Evade"}, grounded=True)
    assert m.read(m.base + ev.rva, 2) == ev.original and block(m) == (False, False)


def test_old_ground_evade_patch_left_by_an_older_client_is_removed():
    m = mem_with_evade()
    ev, = ABILITY_PATCHES["Evade"]
    m.write(m.base + ev.rva, ev.locked)                    # pose par un client 0.6.6 dans ce meme processus
    lock = AbilityLock(m, randomized={"Ground Evade"})
    lock.sync(received=set())
    assert m.read(m.base + ev.rva, 2) == ev.original
    lock.sync(received=set(), jammed={"Evade"})            # la panne "Evade" garde ce patch (sol et air)
    assert m.read(m.base + ev.rva, 2) == ev.locked and block(m) == (True, False)
    lock.sync(received=set())
    assert m.read(m.base + ev.rva, 2) == ev.original


def test_pod_fire_patch_verified_in_game_v104():
    pf, = ABILITY_PATCHES["Pod Fire"]
    # call 0x49EA20 (bouton de tir) -> xor eax,eax ; nop3 : le bouton de tir du Pod lit "non presse"
    assert (pf.rva, pf.original, pf.locked) == (0x4306CF, bytes.fromhex("e84ce30600"), bytes.fromhex("31c00f1f00"))


def test_attack_patches_verified_in_game_v104():
    la, = ABILITY_PATCHES["Light Attack"]
    ha, = ABILITY_PATCHES["Heavy Attack"]
    assert (la.rva, la.original, la.locked) == (0x47A389, bytes.fromhex("e8d24c0200"), bytes.fromhex("31c00f1f00"))
    assert (ha.rva, ha.original, ha.locked) == (0x47A355, bytes.fromhex("e8864c0200"), bytes.fromhex("31c00f1f00"))


def test_pod_program_patches_verified_in_game_v104():
    a, b = ABILITY_PATCHES["Pod Program"]
    assert (a.rva, a.original, a.locked) == (0x529240, bytes.fromhex("e88b53f7ff"), bytes.fromhex("31c00f1f00"))
    assert (b.rva, b.original, b.locked) == (0x5292AE, bytes.fromhex("e81d53f7ff"), bytes.fromhex("31c00f1f00"))


def test_nothing_locked_when_not_allowed():
    m = mem_with_originals()
    lock = AbilityLock(m, randomized={"Double Jump", "Air Dash"})
    lock.sync(received=set())                          # bloque
    lock.sync(received=set(), allowed=False)           # prologue / vaisseau : tout se debloque
    assert m.read(m.base + DJ.rva, 1) == DJ.original
    assert m.read(m.base + AD.rva, len(AD.original)) == AD.original


def test_system_failure_trap_locks_then_restores():
    # avis du testeur : pieges "panne de systeme" (attaque legere / lourde / tir du Pod) comme les effets EMP
    LA, = ABILITY_PATCHES["Light Attack"]
    m = mem_with_originals()
    lock = AbilityLock(m, randomized=set())                  # rien de randomise : seulement le piege
    lock.sync(received=set(), jammed={"Light Attack"})
    assert m.read(m.base + LA.rva, 5) == LA.locked
    lock.sync(received=set(), jammed=set())
    assert m.read(m.base + LA.rva, 5) == LA.original
    # capacite randomisee pas encore recue : reste bloquee apres la panne
    lock2 = AbilityLock(m, randomized={"Light Attack"})
    lock2.sync(received=set(), jammed={"Light Attack"})
    lock2.sync(received=set(), jammed=set())
    assert m.read(m.base + LA.rva, 5) == LA.locked
    lock2.unlock_all()
    assert m.read(m.base + LA.rva, 5) == LA.original


def test_jam_timer():
    from nier_automata.game.traps import Jams
    j = Jams()
    j.start("Pod Fire", 20, now=100.0)
    assert j.active(now=110.0) == {"Pod Fire"}
    j.start("Pod Fire", 20, now=110.0)                       # un 2e piege prolonge
    assert j.active(now=125.0) == {"Pod Fire"} and j.active(now=131.0) == set()


def test_air_dash_patch_keeps_the_ground_dash():
    # un testeur : "the air dash block is also blocking the ground dash". Le blocage teste maintenant le drapeau
    # "au sol" [rbx+0x14A4] : en l'air -> aucune action (0x47E6EB), au sol -> suite normale (0x47E49B).
    from nier_automata.data.abilities import ABILITY_PATCHES
    (p,) = ABILITY_PATCHES["Air Dash"]
    assert p.rva == 0x47E47D and len(p.original) == len(p.locked) == 30
    assert p.locked[:6] == bytes.fromhex("3983a4140000")                         # cmp [rbx+0x14A4], eax
    je = p.rva + 6
    assert p.locked[6:8] == b"\x0f\x84" and je + 6 + int.from_bytes(p.locked[8:12], "little") == 0x47E6EB
    jmp = p.rva + 12
    assert p.locked[12] == 0xEB and jmp + 2 + p.locked[13] == 0x47E49B           # saute le reste du bloc
    assert set(p.locked[14:]) == {0x90}


def test_jam_timer_does_not_run_while_the_game_is_paused():
    # un testeur : "trap times can be stalled in the pause menu" (20 s dans le menu et la panne etait finie)
    from nier_automata.game.traps import Jams
    j = Jams()
    j.start("Evade", 20, now=100.0)
    assert j.active(now=105.0) == {"Evade"}                          # 15 s restantes
    assert j.active(now=160.0, running=False) == {"Evade"}           # 55 s de menu : rien ne s'ecoule
    assert j.active(now=170.0) == {"Evade"}                          # 10 s de jeu : 5 s restantes
    assert j.active(now=176.0) == set()


def test_jam_events_say_when_a_failure_starts_and_ends():
    # un testeur : "no visual feedback" ; le client affiche ces evenements a l'ecran
    from nier_automata.game.traps import Jams
    j = Jams()
    j.start("Evade", 20, now=0.0)
    j.start("Evade", 20, now=1.0)                                    # prolonge : pas un 2e message de debut
    assert j.pop_events() == [("start", "Evade", 20)] and j.pop_events() == []
    j.active(now=10.0)
    assert j.pop_events() == []
    j.active(now=30.0)
    assert j.pop_events() == [("end", "Evade", 0)]
