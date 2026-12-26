from dataclasses import asdict
from hashlib import sha256
import json

import gurobipy as gp
import pandas as pd
import streamlit as st

from grain_data import EXEMPLE, charger
from grain_models import EchecOptimisation, Scenario, resoudre, scenarios_reference


def jeu_exporte(resultats, echecs, scenarios, contenu):
    return json.dumps({"jeu": json.loads(contenu), "scenarios": [asdict(s) for s in scenarios],
                       "resultats": [asdict(r) for r in resultats], "echecs": echecs},
                      ensure_ascii=False, indent=2)


def afficher_resultat(r, donnees):
    st.subheader(r.scenario.nom)
    indicateurs = st.columns(4)
    indicateurs[0].metric("Coût total", f"{r.total:,.2f} TND")
    indicateurs[1].metric("Demande livrée", f"{r.livrees:,.1f} t")
    taux = r.livrees / r.demande if r.demande else 1
    indicateurs[2].metric("Demande satisfaite", f"{taux:.1%}" if r.demande else "Sans demande")
    indicateurs[3].metric("Silos ouverts", len(r.ouverts))
    a, b, c = st.tabs(["Affectations", "Production et stocks", "Expéditions"])
    with a:
        st.dataframe([{"Client": client, "Silo": silo} for client,silo in r.affectations.items()],
                     hide_index=True)
    with b:
        production = pd.DataFrame(r.production)
        volumes = production.groupby("Période")[["Production (t)", "Stock final (t)"]].sum()
        st.bar_chart(volumes.reindex(donnees.periodes), stack=False)
        st.dataframe(production, hide_index=True)
    with c:
        st.dataframe(r.expeditions, hide_index=True)
        if r.expeditions:
            csv = pd.DataFrame(r.expeditions).to_csv(index=False).encode("utf-8-sig")
            st.download_button("Exporter les expéditions (CSV)", csv, "expeditions.csv", "text/csv")


st.set_page_config(page_title="Chaîne céréalière", page_icon="🌾", layout="wide")
st.markdown("""
<style>
.grain-intro {background:#153c37;color:#fff;padding:1.6rem 2rem;border-left:7px solid #d9ad55;}
.grain-intro h1 {font-family:Georgia,serif;color:#fff;line-height:1.05;margin:0 0 .5rem;padding:0;}
.grain-intro p {margin:0;color:#e4efea;}
</style>
<section class="grain-intro">
<h1>Chaîne céréalière</h1>
<p>Planifier les silos, la transformation et les livraisons par période.</p>
</section>
""", unsafe_allow_html=True)

with st.sidebar:
    st.header("Données et scénarios")
    fichier = st.file_uploader("Importer un jeu JSON", type="json")
    contenu = fichier.getvalue() if fichier else EXEMPLE.read_bytes()
    st.download_button("Télécharger le jeu d’exemple", EXEMPLE.read_bytes(), "exemple.json", "application/json")
    try:
        donnees = charger(contenu)
    except ValueError as erreur:
        st.error(str(erreur))
        st.stop()
    st.caption(f"{len(donnees.silos)} silos · {len(donnees.clients)} clients · {len(donnees.periodes)} périodes")
    with st.form("parametres"):
        hausse_demande = st.slider("Variation de la demande (%)", -100, 200, 0)
        hausse_transport = st.slider("Variation du coût de transport (%)", -100, 200, 0)
        fermeture = st.selectbox("Silo indisponible", list(donnees.silos), index=None, placeholder="Aucun")
        lancement = st.form_submit_button("Calculer et comparer", type="primary")

cle = sha256(contenu).hexdigest()
if lancement:
    scenarios = scenarios_reference(donnees)
    if hausse_demande or hausse_transport or fermeture:
        scenarios.append(Scenario("Personnalisé", 1 + hausse_demande / 100, 1 + hausse_transport / 100, fermeture))
    resultats, echecs = [], {}
    with st.spinner("Résolution des trois modèles Gurobi"):
        for scenario in scenarios:
            try:
                resultats.append(resoudre(donnees, scenario))
            except EchecOptimisation as erreur:
                echecs[scenario.nom] = str(erreur)
            except gp.GurobiError as erreur:
                st.error(f"Gurobi · {erreur}")
                st.stop()
    st.session_state["execution"] = cle, resultats, echecs, scenarios

execution = st.session_state.get("execution")
if not execution or execution[0] != cle:
    st.info("Lancez le calcul pour comparer la référence et les variantes de demande, fermeture et transport.")
    st.stop()

_, resultats, echecs, scenarios = execution
reference = next((r.total for r in resultats if r.scenario.nom == "Référence"), None)
par_nom = {r.scenario.nom:r for r in resultats}
lignes = []
for scenario in scenarios:
    r = par_nom.get(scenario.nom)
    delta = 100 * (r.total / reference - 1) if r and reference else None
    lignes.append({"Scénario":scenario.nom, "Statut": "Optimal par étape" if r else echecs[scenario.nom],
                   "Coût (TND)":round(r.total,2) if r else None,
                   "Écart (%)":round(delta,2) if delta is not None else None,
                   "Livré (t)":round(r.livrees,2) if r else None})
st.header("Comparaison des scénarios")
st.dataframe(lignes, hide_index=True)
if resultats:
    couts = pd.DataFrame({r.scenario.nom:r.couts for r in resultats}).T
    st.bar_chart(couts, horizontal=True, stack=True)
    nom = st.selectbox("Détail du scénario", list(par_nom))
    afficher_resultat(par_nom[nom], donnees)
st.download_button("Exporter le bilan et les données (JSON)",
                   jeu_exporte(resultats, echecs, scenarios, contenu), "comparaison.json", "application/json")
