"""Bandes de probabilité de la Synthèse : bruit de calcul flottant.

Une probabilité qui vaut k/10 à une erreur d'arrondi près (``1 - 0.9``
donne 0.09999999999999998) appartient à la bande k, pas à la bande k-1.
Sans la petite marge de ``mnhn_proba_bin``, elle tomberait une bande trop
bas et décalerait le seuil à 75 %.
"""

from __future__ import annotations

import pytest


@pytest.mark.parametrize("value,band", [
    (1 - 0.9, 1),          # 0.09999999999999998
    (0.7 - 0.5, 2),        # 0.19999999999999996
    (1 - 0.8, 2),          # 0.19999999999999996
    (0.0999, 0),           # vraie valeur sous la borne : bande du dessous
    (0.1999, 1),
])
def test_bruit_flottant_sous_une_borne(value, band):
    from synthesis import mnhn_proba_bin
    assert mnhn_proba_bin(value) == band


def test_seuil_75_avec_probas_calculees():
    """Trois contacts sur quatre à 0.2 au bruit près : F75 vaut 0.2."""
    from synthesis import compute_mnhn_synthesis
    headers = ["nom du fichier", "tadarida_taxon", "tadarida_probabilite",
               "observateur_taxon"]
    rows = [["a", "Pippip", 0.7 - 0.5, "Pippip"], ["b", "Pippip", 1 - 0.8, ""],
            ["c", "Pippip", 0.7 - 0.5, ""], ["d", "Pippip", 0.05, ""]]
    sp = compute_mnhn_synthesis(headers, rows)["species"][0]
    assert sp["f75"] == 0.2
