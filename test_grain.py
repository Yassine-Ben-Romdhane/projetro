"""Contrôles de la chaîne céréalière : python -m pytest -q"""
from collections import defaultdict
from dataclasses import replace
from itertools import product
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from grain_data import EXEMPLE, charger, vers_excel
from grain_models import EchecOptimisation, Scenario, resoudre, resoudre_conjoint, scenarios_reference

ETENDU = EXEMPLE.with_name("tunisie-etendu.xlsx")
JEUX = {"exemple": charger(EXEMPLE.read_bytes()), "etendu": charger(ETENDU.read_bytes())}
CAS = [(jeu, s) for jeu, d in JEUX.items() for s in scenarios_reference(d)]
TOL = 1e-4


def verifier(d, s, r):
    """Recalcule chaque contrainte et chaque coût à partir des seuls tableaux affichés, sans Gurobi."""
    somme = lambda lignes, champ, *cles: _cumul(lignes, champ, cles)
    ouverture = sum(d.silos[k].ouverture for k in r.ouverts)
    assert ouverture <= d.budget * s.budget + TOL and s.fermeture not in r.ouverts
    assert set(r.affectations) == set(d.clients) and set(r.affectations.values()) <= set(r.ouverts)
    q = somme(r.production, "Production (t)", "Silo", "Produit", "Période")
    stock = somme(r.production, "Stock final (t)", "Silo", "Produit", "Période")
    lance = somme(r.production, "Lancements", "Silo", "Produit", "Période")
    grain = somme(r.melange, "Grain (t)", "Silo", "Produit", "Période")
    recu = somme(r.expeditions, "Tonnes", "Client", "Produit", "Période")
    for (c, p, t), v in d.demandes.items():
        assert recu[c, p, t] == pytest.approx(v * s.demande, abs=TOL)
    for silo in r.ouverts:
        for i, t in enumerate(d.periodes):
            assert sum(q[silo, p, t] for p in d.produits) <= d.silos[silo].capacite + TOL
            assert sum(stock[silo, p, t] for p in d.produits) <= d.silos[silo].stockage + TOL
            for p, produit in d.produits.items():
                servi = sum(d.demandes[c, p, t] * s.demande for c, k in r.affectations.items() if k == silo)
                avant = stock[silo, p, d.periodes[i-1]] if i else 0
                assert stock[silo, p, t] == pytest.approx(avant + q[silo, p, t] - servi, abs=TOL)
                assert q[silo, p, t] <= TOL or lance[silo, p, t] == 1
                assert grain[silo, p, t] * produit.rendement == pytest.approx(q[silo, p, t], abs=TOL)
                lots = [(d.bles[l["Blé"]], l["Grain (t)"]) for l in r.melange
                        if (l["Silo"], l["Produit"], l["Période"]) == (silo, p, t)]
                total = sum(v for _, v in lots)
                assert sum(b.proteines * v for b, v in lots) >= produit.proteines_min * total - 1e-3
                assert sum(b.humidite * v for b, v in lots) <= produit.humidite_max * total + 1e-3
                assert sum(b.vitrosite * v for b, v in lots) >= produit.vitrosite_min * total - 1e-3
            assert all(stock[silo, p, d.periodes[-1]] <= TOL for p in d.produits)
    for (g, t), v in somme(r.melange, "Grain (t)", "Blé", "Période").items():
        assert v <= d.bles[g].disponibilite + TOL
    for (k, t), v in somme(r.expeditions, "Tonnes", "Liaison", "Période").items():
        assert v <= d.liaisons[k].capacite + TOL and r.affectations[d.liaisons[k].client] == d.liaisons[k].silo
    attendus = {
        "Ouverture": ouverture,
        "Production": sum((d.produits[p].fabrication + d.silos[k].surcout) * q[k, p, t]
                          + d.produits[p].stockage * stock[k, p, t] + d.produits[p].lancement * lance[k, p, t]
                          for k, p, t in q),
        "Matières": sum(d.bles[l["Blé"]].prix * l["Grain (t)"]
                        * (s.importation if d.bles[l["Blé"]].origine == "Import" else 1) for l in r.melange),
        "Transport": sum(s.transport * d.liaisons[l["Liaison"]].cout * l["Tonnes"] for l in r.expeditions)}
    assert r.couts == pytest.approx(attendus, abs=0.05)


def _cumul(lignes, champ, cles):
    cumul = defaultdict(float)
    for ligne in lignes:
        cumul[tuple(ligne[c] for c in cles)] += ligne[champ]
    return cumul


def tenter(solveur, d, s):
    try:
        return solveur(d, s)
    except EchecOptimisation as echec:
        assert "incompatibles" in str(echec)
        return None


@pytest.mark.parametrize("jeu,scenario", CAS, ids=[f"{j}-{s.nom}" for j, s in CAS])
def test_modeles(jeu, scenario):
    """Solutions réalisables et le modèle conjoint n'est jamais plus cher que la chaîne."""
    d = JEUX[jeu]
    chaine, conjoint = tenter(resoudre, d, scenario), tenter(resoudre_conjoint, d, scenario)
    for r in filter(None, (chaine, conjoint)):
        verifier(d, scenario, r)
    if chaine:
        assert conjoint.total <= chaine.total * (1 + 1e-6)
    assert conjoint is not None  # il anticipe la pointe par le stock là où la chaîne renonce
    assert chaine is None or scenario.nom != "Demande +20 %"


def test_valeurs_de_reference():
    """Ouverture, production et transport du premier compte rendu, inchangés."""
    couts = resoudre(JEUX["exemple"], Scenario("Référence")).couts
    assert couts["Ouverture"] == pytest.approx(4700) and couts["Production"] == pytest.approx(50549.5)
    assert couts["Transport"] == pytest.approx(6182)


def test_optimum_par_enumeration():
    """Les 27 affectations possibles, imposées une à une, ne battent jamais le modèle conjoint."""
    d, s = JEUX["exemple"], Scenario("Référence")
    totaux = []
    for choix in product(d.silos, repeat=len(d.clients)):
        paires = set(zip(choix, d.clients))
        force = replace(d, liaisons={k: l for k, l in d.liaisons.items() if (l.silo, l.client) in paires})
        r = tenter(resoudre_conjoint, force, s)
        if r:
            totaux.append(r.total)
    assert len(totaux) > 1 and min(totaux) == pytest.approx(resoudre_conjoint(d, s).total, abs=0.5)


def test_infaisabilite_expliquee():
    with pytest.raises(EchecOptimisation, match="budget") as echec:
        resoudre(JEUX["exemple"], Scenario("x", demande=1.2))
    assert "Décembre" in str(echec.value)
    with pytest.raises(EchecOptimisation, match="disponibilité du blé"):
        resoudre(JEUX["etendu"], Scenario("x", demande=1.2, budget=1.35))
    with pytest.raises(EchecOptimisation, match="liaisons trop étroites.*Bizerte"):
        resoudre_conjoint(JEUX["exemple"], Scenario("x", demande=1.5))


def test_cas_limites():
    d = JEUX["exemple"]
    assert resoudre_conjoint(d, Scenario("x", demande=0)).livrees == 0
    aucune = replace(d, liaisons={k: replace(l, capacite=1) for k, l in d.liaisons.items()})
    assert tenter(resoudre, aucune, Scenario("x")) is None


def test_excel_equivaut_au_json():
    assert charger(vers_excel(EXEMPLE.read_bytes())) == JEUX["exemple"]


def modifie(chemin, valeur):
    doc = json.loads(EXEMPLE.read_bytes())
    *debut, fin = chemin
    cible = doc
    for cle in debut:
        cible = cible[cle]
    cible[fin] = valeur
    return json.dumps(doc)


@pytest.mark.parametrize("contenu", [
    b"xx", b"[]", b"{}", b"\xff\xfe\xfa", b"PK\x03\x04abime",
    modifie(["silos", 0, "capacite"], -1), modifie(["silos", 0, "capacite"], "abc"),
    modifie(["silos", 1, "id"], "Nord"), modifie(["silos", 0, "lat"], 123), modifie(["clients", 0], "Bizerte"),
    modifie(["produits", 0, "rendement"], 0), modifie(["bles", 0, "origine"], "Mars"),
    modifie(["liaisons", 0, "silo"], "Inconnu"), modifie(["demandes"], []), modifie(["budget"], None),
    vers_excel(modifie(["demandes", 0, "tonnes"], None))])
def test_import_invalide(contenu):
    with pytest.raises(ValueError):
        charger(contenu if isinstance(contenu, bytes) else contenu.encode())


def test_interface():
    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=60).run()
    assert not app.exception
    app.sidebar.slider[0].set_value(20)
    app.sidebar.slider[3].set_value(40)
    next(b for b in app.button if b.label == "Calculer et comparer").click().run()
    assert not app.exception
    tableau = app.dataframe[0].value
    assert list(tableau["Scénario"]) == [s.nom for s in scenarios_reference(JEUX["exemple"])] + ["Personnalisé"]
    assert tableau["Statut"].tolist().count("Conjoint seul") == 1
    for nom in ("Blé importé +40 %", "Personnalisé"):
        next(x for x in app.selectbox if x.label == "Détail du scénario").select(nom).run()
        assert not app.exception
