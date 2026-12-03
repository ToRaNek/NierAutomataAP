"""Blocage/deblocage des capacites de 2B selon les objets AP recus."""
from __future__ import annotations

from typing import Optional

from ..data.abilities import ABILITY_PATCHES, EVADE_BLOCK, EVADE_BLOCK_RVA

# "Ground Evade" et "Air Dash" se partagent le meme bloc de code (EVADE_BLOCK) : une variante par combinaison.
SHARED = ("Ground Evade", "Air Dash")


class AbilityLock:
    def __init__(self, mem, randomized: set[str]):
        self.mem = mem
        self.randomized = {a for a in randomized if a in ABILITY_PATCHES or a in SHARED}
        self.jammed: set[str] = set()      # pannes en cours (pieges "System Failure")

    def _write(self, rva: int, want: bytes, known) -> None:
        addr = self.mem.base + rva
        cur = self.mem.read(addr, len(want))
        if cur == want or cur not in known:
            return  # deja bon, ou octets inattendus (autre version) : ne jamais ecrire
        getattr(self.mem, "write_code", self.mem.write)(addr, want)

    def _set(self, patch_name: str, locked: bool) -> None:
        for p in ABILITY_PATCHES[patch_name]:
            self._write(p.rva, p.locked if locked else p.original, (p.original, p.locked))

    def _set_evade(self, ground: bool, air: bool) -> None:
        self._write(EVADE_BLOCK_RVA, EVADE_BLOCK[(ground, air)], tuple(EVADE_BLOCK.values()))

    def sync(self, received: set[str], grounded: Optional[bool] = None, allowed: bool = True,
             jammed=frozenset()) -> None:
        """grounded n'est plus utilise : le bloc d'esquive teste lui-meme si 2B est au sol."""
        if not allowed:
            self.unlock_all()
            return
        jammed = {a for a in jammed if a in ABILITY_PATCHES}
        for name in self.randomized:
            if name not in SHARED:
                self._set(name, locked=name not in received or name in jammed)
        if self.randomized & set(SHARED):
            self._set_evade(*(n in self.randomized and n not in received for n in SHARED))
            if "Ground Evade" in self.randomized:
                # l'ancien blocage de "Ground Evade" passait par le patch "Evade" : il ne sert plus qu'a la panne
                self._set("Evade", locked="Evade" in jammed)
        for name in (jammed | self.jammed) - self.randomized:
            self._set(name, locked=name in jammed)
        self.jammed = jammed

    def unlock_all(self) -> None:
        for name in (self.randomized | self.jammed) - set(SHARED):
            self._set(name, locked=False)
        if self.randomized & set(SHARED):
            self._set_evade(False, False)
            self._set("Evade", locked=False)
        self.jammed = set()
