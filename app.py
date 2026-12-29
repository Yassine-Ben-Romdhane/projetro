from dataclasses import asdict
from hashlib import sha256
from html import escape
from io import BytesIO
import json

import altair as alt
import folium
from folium.plugins import AntPath
import gurobipy as gp
import pandas as pd
import streamlit as st

from grain_data import EXEMPLE, charger, lire, vers_excel
from grain_models import EchecOptimisation, Scenario, resoudre, resoudre_conjoint, scenarios_reference

# Palette contrôlée pour le daltonisme (écart adjacent minimal ΔE 14 en protanopie)
PALETTE = ["#08875f", "#d99a12", "#2f6fc4", "#d4552f", "#8a5fc7"]
GRIS = "#8b938c"
POSTES = ["Ouverture", "Production", "Matières", "Transport"]
METHODES = {"Modèle conjoint": resoudre_conjoint, "Chaîne": resoudre}
CHAINE = """digraph {
  rankdir=LR; bgcolor="transparent"; nodesep=0.25; ranksep=0.55;
  node [shape=box style="filled,rounded" fontname="Helvetica" fontsize=12 color="#153c37" fillcolor="#153c37" fontcolor="white" margin="0.2,0.12"];
  edge [fontname="Helvetica" fontsize=10 color="#d99a12" fontcolor="#15342e" penwidth=2];
  D [label="Données\\nJSON ou Excel" fillcolor="#eaf1e9" fontcolor="#15342e"];
  L [label="1 · Localisation\\nPLNE"]; P [label="2 · Production\\nPLM"]; M [label="3 · Mélange\\nPL"]; T [label="4 · Distribution\\nPL"];
  D -> L; L -> P [label="silos ouverts,\\nclients affectés"]; P -> M [label="tonnes par silo,\\nproduit, période"]; L -> T [label="affectations"];
}"""


def fr(valeur, decimales=0):
    """Nombre au format français, avec espace fine insécable pour les milliers."""
    return f"{valeur:,.{decimales}f}".replace(",", "\u202f").replace(".", ",")


def propre(texte):
    """Nom venu d'un fichier importé, neutralisé pour le HTML et le JavaScript de la carte."""
    return escape(str(texte)).replace("`", "&#96;").replace("$", "&#36;").replace("\\", "&#92;")


def couleurs(noms):
    return {nom: PALETTE[i] if i < len(PALETTE) else GRIS for i, nom in enumerate(noms)}


def barres(donnees, x, y, serie, teintes, **options):
    presentes = [nom for nom in teintes if nom in set(donnees[serie])]
    return alt.Chart(donnees).mark_bar(stroke="#f9faf6", strokeWidth=2, cornerRadiusEnd=4).encode(
        x=x, y=y, order=alt.Order("ordre:Q"),
        color=alt.Color(f"{serie}:N", scale=alt.Scale(domain=presentes, range=[teintes[n] for n in presentes]),
                        legend=alt.Legend(title=None, orient="top")),
        **options).transform_calculate(ordre=f"indexof({json.dumps(presentes)}, datum['{serie}'])").configure(
        locale={"number": {"decimal": ",", "thousands": "\u202f", "grouping": [3], "currency": ["", ""]}})


def tableau_fr(lignes, conteneur=st, **colonnes):
    """Tableau aux nombres arrondis et affichés selon la langue du navigateur."""
    donnees = pd.DataFrame(lignes).round(3)
    formats = {nom: st.column_config.NumberColumn(format="localized") for nom in donnees.select_dtypes("number")}
    conteneur.dataframe(donnees, hide_index=True, placeholder="—", column_config=formats | colonnes)


def exporter_json(execution, contenu):
    return json.dumps({"jeu": lire(contenu), "scenarios": [
        {"parametres": asdict(e["scenario"]), "echecs": e["echecs"],
         "resultats": {m: asdict(r) for m, r in e["resultats"].items()}} for e in execution]},
        ensure_ascii=False, indent=2)


def exporter_excel(tableau, resultat):
    sortie = BytesIO()
    with pd.ExcelWriter(sortie) as classeur:
        for nom, lignes in (("Comparaison", tableau), ("Production", resultat.production),
                            ("Mélange", resultat.melange), ("Livraisons", resultat.expeditions)):
            pd.DataFrame(lignes).to_excel(classeur, sheet_name=nom, index=False)
    return sortie.getvalue()


def carte(d, r, periode):
    """Flux animés, d'épaisseur proportionnelle aux tonnes, du silo vers le client."""
    teintes = couleurs(d.silos)
    points = [(s.lat, s.lon) for s in d.silos.values()] + list(d.clients.values())
    m = folium.Map(tiles="Esri.WorldGrayCanvas", control_scale=True, scrollWheelZoom=False, zoomSnap=0.25)
    m.fit_bounds([[min(p[i] for p in points) for i in (0, 1)], [max(p[i] for p in points) for i in (0, 1)]],
                 padding=(35, 35))
    flux = {}
    for ligne in r.expeditions:
        if periode in (None, ligne["Période"]):
            cumul = flux.setdefault((ligne["Silo"], ligne["Client"]), [0, 0])
            cumul[0] += ligne["Tonnes"]
            cumul[1] += ligne["Coût (TND)"]
    maximum = max((tonnes for tonnes, _ in flux.values()), default=1)
    recus = {}
    for (s, c), (tonnes, cout) in flux.items():
        recus[c] = recus.get(c, 0) + tonnes
        AntPath([(d.silos[s].lat, d.silos[s].lon), d.clients[c]], color=teintes[s], pulse_color="#ffffff",
                weight=3 + 9 * tonnes / maximum, opacity=0.85, delay=900, dash_array=[12, 22],
                tooltip=f"<b>{propre(s)} → {propre(c)}</b><br>{fr(tonnes, 1)} t · {fr(cout)} TND").add_to(m)
    for c, lieu in d.clients.items():
        folium.CircleMarker(lieu, radius=8, color="#15342e", weight=2, fill=True, fill_color="#ffffff", fill_opacity=1,
                            tooltip=f"<b>{propre(c)}</b><br>{fr(recus.get(c, 0), 1)} t reçues").add_to(m)
        folium.Marker(lieu, icon=folium.DivIcon(icon_anchor=(-12, 9), html=(
            f'<div style="font:600 12px sans-serif;color:#15342e;white-space:nowrap;'
            f'text-shadow:0 0 3px #fff,0 0 3px #fff,0 0 3px #fff">{propre(c)}</div>'))).add_to(m)
    for s, silo in d.silos.items():
        ouvert = s in r.ouverts
        folium.Marker((silo.lat, silo.lon), z_index_offset=1000, icon=folium.DivIcon(icon_anchor=(34, 34), html=(
            f'<div style="width:68px;text-align:center;font:700 11px sans-serif;padding:5px 0;border-radius:6px;'
            f'color:#fff;background:{teintes[s] if ouvert else GRIS};box-shadow:0 1px 5px #0006;'
            f'{"" if ouvert else "text-decoration:line-through;opacity:.8"}">{propre(s)}</div>')),
            tooltip=f"<b>Silo {propre(s)}</b><br>{'ouvert' if ouvert else 'non retenu'} · "
                    f"{fr(silo.capacite)} t/période · {fr(silo.ouverture)} TND").add_to(m)
    return m.get_root().render()


def onglet_production(d, r):
    production = pd.DataFrame(r.production)
    teintes = couleurs(d.silos)
    axe = alt.X("Période:N", sort=list(d.periodes), title=None, axis=alt.Axis(labelAngle=0))
    for colonne, champ, titre in zip(st.columns(2), ("Production (t)", "Stock final (t)"),
                                     ("Production par période", "Stock en fin de période")):
        cumul = production.groupby(["Silo", "Période"], as_index=False)[champ].sum()
        colonne.markdown(f"**{titre}** (tonnes)")
        colonne.altair_chart(barres(cumul, axe, alt.Y(f"{champ}:Q", title=None), "Silo", teintes,
                                    tooltip=["Silo", "Période", alt.Tooltip(f"{champ}:Q", format=",.1f")]))
    tableau_fr(production)


def onglet_melange(d, r):
    melange = pd.DataFrame(r.melange)
    if melange.empty:
        st.info("Aucun grain à moudre dans ce scénario.")
        return
    cumul = melange.groupby(["Blé", "Produit"], as_index=False)["Grain (t)"].sum()
    st.markdown("**Composition des mélanges** (part de chaque blé)")
    st.altair_chart(barres(
        cumul, alt.X("Grain (t):Q", stack="normalize", title=None, axis=alt.Axis(format="%")),
        alt.Y("Produit:N", title=None), "Blé", couleurs(d.bles),
        tooltip=["Blé", "Produit", alt.Tooltip("Grain (t):Q", format=",.1f")]).properties(height=170))
    qualite = []
    for p, produit in d.produits.items():
        lots = cumul[cumul["Produit"] == p]
        total = lots["Grain (t)"].sum()
        if total:
            moyenne = {q: sum(getattr(d.bles[g], q) * t for g, t in zip(lots["Blé"], lots["Grain (t)"])) / total
                       for q in ("proteines", "humidite", "vitrosite")}
            qualite.append({"Produit": p, "Grain moulu (t)": total,
                            "Protéines (%)": f"{fr(moyenne['proteines'], 2)} ≥ {fr(produit.proteines_min, 1)}",
                            "Humidité (%)": f"{fr(moyenne['humidite'], 2)} ≤ {fr(produit.humidite_max, 1)}",
                            "Vitrosité (%)": f"{fr(moyenne['vitrosite'], 1)} ≥ {fr(produit.vitrosite_min, 1)}"})
    gauche, droite = st.columns(2)
    gauche.markdown("**Qualité moyenne obtenue et seuil exigé**")
    tableau_fr(qualite, gauche)
    droite.markdown("**Approvisionnement par lot**")
    lots = melange.groupby("Blé", as_index=False)[["Grain (t)", "Coût (TND)"]].sum()
    lots.insert(1, "Origine", [d.bles[g].origine for g in lots["Blé"]])
    lots["Part du disponible"] = [t / (d.bles[g].disponibilite * len(d.periodes)) if d.bles[g].disponibilite else 0
                                  for g, t in zip(lots["Blé"], lots["Grain (t)"])]
    tableau_fr(lots, droite, **{
        "Part du disponible": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)})


st.set_page_config(page_title="Chaîne céréalière", page_icon="🌾", layout="wide")
st.markdown("""
<style>
.block-container {padding-top:2.4rem;}
.grain-intro {background:linear-gradient(110deg,#153c37 55%,#1f5c4d);color:#fff;padding:1.5rem 2rem;border-left:7px solid #d9ad55;margin-bottom:1rem;}
.grain-intro h1 {font-family:Georgia,serif;color:#fff;line-height:1.05;margin:0 0 .5rem;padding:0;}
.grain-intro p {margin:0;color:#e4efea;}
[data-testid="stMetric"] {background:#fff;border:1px solid #dbe5da;border-top:3px solid #d9ad55;padding:.8rem 1rem;}
</style>
<section class="grain-intro">
<h1>Chaîne céréalière</h1>
<p>Ouvrir les silos, planifier la mouture, composer les mélanges de blé et livrer, période par période.</p>
</section>
""", unsafe_allow_html=True)

with st.sidebar:
    st.header("Données et scénarios")
    fichier = st.file_uploader("Importer un jeu (JSON ou Excel)", type=["json", "xlsx"])
    contenu = fichier.getvalue() if fichier else EXEMPLE.read_bytes()
    gauche, droite = st.columns(2)
    gauche.download_button("Modèle JSON", EXEMPLE.read_bytes(), "exemple.json", "application/json", width="stretch")
    droite.download_button("Modèle Excel", vers_excel(EXEMPLE.read_bytes()), "exemple.xlsx", width="stretch")
    try:
        donnees = charger(contenu)
    except ValueError as erreur:
        st.error(str(erreur))
        st.stop()
    with st.form("parametres"):
        st.markdown("**Scénario personnalisé**")
        demande = st.slider("Demande (%)", -100, 200, 0)
        transport = st.slider("Coût du transport (%)", -100, 200, 0)
        importation = st.slider("Prix du blé importé (%)", -100, 200, 0)
        budget = st.slider("Budget d’ouverture (%)", -100, 200, 0)
        fermeture = st.selectbox("Silo en panne", list(donnees.silos), index=None, placeholder="Aucun")
        lancement = st.form_submit_button("Calculer et comparer", type="primary", width="stretch")

cle = sha256(contenu).hexdigest()
avancement = st.empty()  # emplacement permanent : sinon le premier rafraîchissement réinitialise les onglets
if lancement:
    scenarios = scenarios_reference(donnees)
    if demande or transport or importation or budget or fermeture:
        scenarios.append(Scenario("Personnalisé", 1 + demande / 100, 1 + transport / 100,
                                  1 + importation / 100, 1 + budget / 100, fermeture))
    execution = []
    for i, scenario in enumerate(scenarios):
        avancement.progress(i / len(scenarios), f"Résolution Gurobi · {scenario.nom}")
        essai = {"scenario": scenario, "resultats": {}, "echecs": {}}
        for methode, solveur in METHODES.items():
            try:
                essai["resultats"][methode] = solveur(donnees, scenario)
            except EchecOptimisation as erreur:
                essai["echecs"][methode] = str(erreur)
            except gp.GurobiError as erreur:
                avancement.empty()
                st.error(f"Gurobi · {erreur}")
                st.stop()
        execution.append(essai)
    avancement.empty()
    st.session_state["execution"] = cle, execution

if st.session_state.get("execution", (None,))[0] != cle:
    for colonne, (libelle, valeur) in zip(st.columns(6), (
            ("Silos candidats", donnees.silos), ("Clients", donnees.clients), ("Produits", donnees.produits),
            ("Lots de blé", donnees.bles), ("Périodes", donnees.periodes), ("Liaisons", donnees.liaisons))):
        colonne.metric(libelle, len(valeur))
    st.subheader("Quatre modèles qui se transmettent leurs décisions")
    st.graphviz_chart(CHAINE, width="stretch")
    st.info("Cliquez sur **Calculer et comparer** : chaque scénario est résolu par la chaîne, puis par un modèle "
            "conjoint qui prend toutes les décisions ensemble.")
    with st.expander("Données chargées"):
        brut = lire(contenu)
        listes = [nom for nom in brut if isinstance(brut[nom], list)]
        for onglet, nom in zip(st.tabs([nom.capitalize() for nom in listes]), listes):
            onglet.dataframe(brut[nom], hide_index=True)
    st.stop()

execution = st.session_state["execution"][1]
reference = execution[0]["resultats"].get("Modèle conjoint")
tableau = []
for essai in execution:
    chaine, conjoint = essai["resultats"].get("Chaîne"), essai["resultats"].get("Modèle conjoint")
    tableau.append({
        "Scénario": essai["scenario"].nom,
        "Statut": "Optimal" if chaine and conjoint else "Conjoint seul" if conjoint else "Infaisable",
        "Modèle conjoint (TND)": round(conjoint.total, 2) if conjoint else None,
        "Chaîne (TND)": round(chaine.total, 2) if chaine else None,
        "Surcoût de la chaîne (%)": round(100 * (chaine.total / conjoint.total - 1), 3) + 0.0  # évite « -0 »
        if chaine and conjoint and conjoint.total else None,
        "Écart à la référence (%)": round(100 * (conjoint.total / reference.total - 1), 2)
        if conjoint and reference and reference.total else None,
        "Livré (t)": round(conjoint.livrees, 1) if conjoint else None})

st.header("Comparaison des scénarios")
tableau_fr(tableau)
for essai in execution:
    if essai["echecs"]:
        suite = "" if len(essai["echecs"]) == len(METHODES) else " avec la chaîne, pas avec le modèle conjoint"
        with st.expander(f"Pourquoi « {essai['scenario'].nom} » échoue{suite}", icon="⚠️"):
            for message in essai["echecs"].values():
                st.write(message)

resolus = {e["scenario"].nom: e for e in execution if e["resultats"]}
if resolus:
    couts = pd.DataFrame([{"Scénario": nom, "Poste": poste, "Coût (TND)": r.couts[poste]}
                          for nom, e in resolus.items() for r in [next(iter(e["resultats"].values()))]
                          for poste in POSTES])
    st.altair_chart(barres(couts, alt.X("Coût (TND):Q", title=None),
                           alt.Y("Scénario:N", sort=list(resolus), title=None, axis=alt.Axis(labelLimit=260)),
                           "Poste", dict(zip(POSTES, PALETTE)),
                           tooltip=["Scénario", "Poste", alt.Tooltip("Coût (TND):Q", format=",.2f")])
                    .properties(height=60 + 38 * len(resolus)))

    gauche, droite = st.columns([3, 2], vertical_alignment="bottom")
    nom = gauche.selectbox("Détail du scénario", list(resolus))
    resultats = resolus[nom]["resultats"]
    methode = droite.segmented_control("Méthode", list(resultats), default=next(iter(resultats)), required=True)
    r = resultats.get(methode) or next(iter(resultats.values()))
    colonnes = st.columns(5)
    ecart = 100 * (r.total / reference.total - 1) if reference and reference.total else 0
    colonnes[0].metric("Coût total (TND)", fr(r.total), f"{fr(ecart, 2)} %" if abs(ecart) > 0.005 else None, "inverse")
    colonnes[1].metric("Livré (t)", fr(r.livrees, 1))
    colonnes[2].metric("Coût par tonne (TND)", fr(r.total / r.livrees, 1) if r.livrees else "—")
    colonnes[3].metric("Silos ouverts", f"{len(r.ouverts)} / {len(donnees.silos)}")
    colonnes[4].metric("Lancements", sum(ligne["Lancements"] for ligne in r.production))

    vue_carte, vue_production, vue_melange, vue_livraisons = st.tabs(
        ["Carte des flux", "Production et stocks", "Mélange des blés", "Livraisons"])
    with vue_carte:
        periode = st.segmented_control("Période", ["Toutes", *donnees.periodes], default="Toutes", required=True)
        st.iframe(carte(donnees, r, None if periode == "Toutes" else periode), height=560)
    with vue_production:
        onglet_production(donnees, r)
    with vue_melange:
        onglet_melange(donnees, r)
    with vue_livraisons:
        st.dataframe([{"Client": client, "Silo": silo} for client, silo in r.affectations.items()], hide_index=True)
        tableau_fr(r.expeditions)
        st.download_button("Exporter les livraisons (CSV)",
                           pd.DataFrame(r.expeditions).to_csv(index=False).encode("utf-8-sig"),
                           "livraisons.csv", "text/csv")
    st.download_button("Exporter ce scénario (Excel)", exporter_excel(tableau, r), "resultats.xlsx")
st.download_button("Exporter toute l’étude (JSON)", exporter_json(execution, contenu),
                   "comparaison.json", "application/json")
