"""Les tests n'écrivent jamais dans le vrai Suivi de l'utilisateur.

Sans Suivi dans les préférences ni dans le dossier courant, ChiroTool
cherche « Suivi analyse Chiros AAAA.xlsx » dans le dossier parent du code.
Sur le poste du développeur, c'est le vrai Suivi : un test qui lançait
« Préparer » sans remplacer ``suivi._default_path`` y a ajouté une ligne.

Ces tests ne touchent à aucun fichier tant que le Suivi par défaut n'est
pas prouvé dans le dossier temporaire de pytest.
"""

import wave
from datetime import datetime
from pathlib import Path


def _inside_pytest_temp(path, tmp_path_factory) -> bool:
    base = Path(tmp_path_factory.getbasetemp()).resolve()
    return base in Path(path).resolve().parents


def test_le_suivi_par_defaut_est_dans_un_dossier_temporaire(tmp_path_factory):
    import suivi
    for year in (None, 2025, 2026):
        p = suivi._default_path(year)
        assert _inside_pytest_temp(p, tmp_path_factory), p


def test_preparer_ecrit_le_suivi_du_dossier_temporaire(tmp_path,
                                                        tmp_path_factory,
                                                        monkeypatch):
    """Le cas réel : « Préparer » d'une nuit, sans Suivi remplacé."""
    import pipeline
    import suivi
    import suivi_write
    from naming import SessionMeta

    # Aucune écriture possible : l'écrivain du Suivi est remplacé d'abord.
    opened = []

    class _Recorder:
        def __init__(self, path, *a, **k):
            opened.append(Path(path))
            raise RuntimeError("écriture du Suivi interdite dans ce test")

    monkeypatch.setattr(suivi_write, "SuiviWriter", _Recorder)

    target = suivi._default_path(2026)
    assert _inside_pytest_temp(target, tmp_path_factory), target
    target.write_bytes(b"")  # présence seule, dans le dossier temporaire

    night = tmp_path / "campagne" / "nuit"
    night.mkdir(parents=True)
    with wave.open(str(night / "SMU03126_20260831_220000.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(384000)
        w.writeframes(b"\x01\x02" * 1000)
    meta = SessionMeta(date_debut=datetime(2026, 8, 31),
                       n_site_tadarida="999999", n_point_fixe="Z1",
                       n_passage=1, n_enregistreur=1, n_serie="SMU03126",
                       nom_contrat="test")
    out = pipeline.run_phase_prep(night, meta, dry_run=False, force=False)

    assert "error" not in out, out
    assert opened == [target]
