"""
safe_cells.py : cellules d'export qu'un tableur ne lit pas comme une formule.

Sans interface, testable seul. Un registre ``.db`` reçu d'un autre poste, un
Suivi importé ou le portail peuvent porter un texte qui commence par ``=``
(``=HYPERLINK(...)``). À l'ouverture de l'export, le tableur l'exécuterait.

- CSV : une chaîne qui commence par ``=``, ``+``, ``-``, ``@``, une
  tabulation ou un retour chariot reçoit une apostrophe devant. Un nombre
  écrit en texte (``-3``, ``-0,5``) reste tel quel.
- xlsx : openpyxl fait une formule de toute chaîne qui commence par ``=``.
  La cellule est forcée en texte, sa valeur ne change pas : ChiroTool relit
  ces tableurs et doit y retrouver la même chaîne. Nombres et dates gardent
  leur type.
"""

from __future__ import annotations

import csv
import re

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?")


def csv_safe(value):
    """Valeur de cellule CSV qu'un tableur ne prend pas pour une formule."""
    if (isinstance(value, str) and value.startswith(_FORMULA_START)
            and not _NUMBER_RE.fullmatch(value)):
        return "'" + value
    return value


class _SafeCsvWriter:
    """``csv.writer`` dont chaque ligne passe par :func:`csv_safe`."""

    def __init__(self, writer):
        self._writer = writer

    def writerow(self, row):
        return self._writer.writerow([csv_safe(v) for v in row])

    def writerows(self, rows):
        for row in rows:
            self.writerow(row)


def safe_csv_writer(f, **kwargs) -> _SafeCsvWriter:
    """Comme ``csv.writer(f, **kwargs)``, cellules assainies à l'écriture."""
    return _SafeCsvWriter(csv.writer(f, **kwargs))


def xlsx_set_safe(cell, value) -> None:
    """``cell.value = value`` ; une chaîne qui commence par ``=`` reste du texte."""
    cell.value = value
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"


def xlsx_safe_row(ws, values) -> list:
    """Ligne pour ``ws.append`` : une chaîne qui commence par ``=`` reste du texte.

    Marche avec un classeur normal ou ``write_only``. Les autres valeurs
    passent telles quelles (types d'origine conservés).
    """
    from openpyxl.cell import WriteOnlyCell

    out = []
    for v in values:
        if isinstance(v, str) and v.startswith("="):
            cell = WriteOnlyCell(ws, value=v)
            cell.data_type = "s"
            v = cell
        out.append(v)
    return out
