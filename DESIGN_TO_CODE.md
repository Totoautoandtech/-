# Stitch ↔ Antigravity — Connexion Design → Code (Vesper)

Guide pour **connecter les deux outils ensemble** : **Stitch** génère le design de
l'interface Vesper, **Antigravity** traduit ce design en code.

> Prérequis : compte Google (gratuit). Antigravity gratuit (quota hebdo).
> Stitch gratuit (limite mensuelle ~350 générations).

## Le principe

```
Stitch (design)  ──MCP──▶  Antigravity (code)  ──▶  static/ (code Vesper)
        ▲                     │
        └──── DESIGN.md ─────┘   (source de vérité partagée)
```

- **Stitch** = le designer : il génère écrans, maquettes, HTML/CSS.
- **Antigravity** = le bâtisseur : il lit le design et écrit le code.
- **`DESIGN.md`** = le contrat partagé : Stitch s'y conforme, Antigravity s'y conforme.

## Étape 1 — Générer la clé Stitch API

1. Ouvrir `stitch.withgoogle.com`
2. Logo profil (haut droit) → **Stitch settings**
3. Section **Developer & API** → **Create API Key**
4. Copier la clé **immédiatement** (elle n'est pas remontée ensuite).

> ⚠️ La clé reste **local / serveur**. Ne jamais l'embedder dans du code frontal
> ni la commiter. Utiliser une variable d'env (`STITCH_API_KEY`).

## Étape 2 — Installer Antigravity

1. Télécharger Antigravity : `antigravity.google`
2. Lancement → Agent Manager (`Cmd/Ctrl + E`)
3. Ouvrir le workspace du repo Vesper (`/home/user/-` ou ton clone local)

## Étape 3 — Connecter le MCP Stitch à Antigravity

1. Dans Antigravity : panneau Agent → menu **« … »** → **MCP Servers**
2. Chercher **« Stitch »** → **Install**
3. Quand demandé, coller la **Stitch API Key**
4. Vérifier dans le chat agent : **« List my Stitch projects »**
   → si tes projets Stitch apparaissent, la connexion est OK.

> La config MCP du projet est déjà fournie dans **`.mcp.json`** :
> ```json
> { "mcpServers": { "stitch": { "url": "https://mcp.stitch.withgoogle.com/v1",
>   "headers": { "Authorization": "Bearer ${STITCH_API_KEY}" } } } }
> ```
> Définir `STITCH_API_KEY` dans `.env.local` (gitignored) ou dans les secrets Antigravity.

## Étape 4 — Travailler sur le design Vesper

### A. Créer un écran dans Stitch
1. `stitch.withgoogle.com` → **Start a new design** → **Web**
2. Modèle : **Gemini 3** (3.0 Flash / 3.1 Pro)
3. Prompt (le style est imposé par `DESIGN.md`) :

   ```
   Design a screen for "Vesper, a video studio wizard".
   Dark theme, deep black background (#000000), white text (#f5f5f7),
   secondary text #9a9aa2, soft white cards (rgba(255,255,255,.2)),
   a subtle blue-violet glow accent (rgba(150,160,255,.16)).
   Uppercase tracked labels (11px, letter-spacing .16em).
   Step 1 — Source: a title, a large textarea "Ton idée", a source URL input,
   and a primary button "Commencer". Rounded cards, soft shadow.
   Follow the DESIGN.md system.
   ```

4. Générer → affiner → nommer le projet (ex. `vesper-step1-source`)

### B. Faire lire le design à Antigravity
Dans le chat Antigravity :
```
Use the Stitch MCP to fetch the "vesper-step1-source" project.
Extract the colors and typography, confirm they match DESIGN.md,
then generate the screen as vanilla HTML/CSS in static/, using the
existing CSS variables from static/styles.css.
```

### C. Itérer
- Si tu changes un bouton (couleur, forme) dans Stitch →
  demander à Antigravity : **« I updated the design at that URL. Please refresh the code. »**
- Antigravity re-lit le design via le MCP et corrige `static/`.

## Étape 5 — Garder le design et le code alignés

- **Toujours** partir de `DESIGN.md` (sans-faille). C'est le contrat.
- Chaque nouvel écran → Stitch d'abord → Antigravity ensuite.
- Après génération, vérifier :
  - couleurs via tokens `var(--*)` (pas de hex en dur)
  - typographie `h2` en uppercase tracking
  - composants `.btn` / `.btn.pri` / `.card`
- Les écrans de Vesper à produire : Source, Édition, Ton idée, Source,
  Référence & Réglages, Travaux RsT, Vidéos trouvées, Historique.

## Limites connues

- Export **HTML/CSS uniquement** (React/Vue/SwiftUI en roadmap).
- Pas de design tokens natifs → `DESIGN.md` fait office de workaround.
- Stitch = single-user, pas de collaboratif temps réel.
- Complexité de layout → parfois plusieurs itérations nécessaires.

## Résume des 3 outils

| Outil | Rôle | Coût |
|---|---|---|
| **Stitch** | Design (écrans, maquettes) | Gratuit (limite mensuelle) |
| **Antigravity** | Code (traduit le design) | Gratuit (quota hebdo) |
| **DESIGN.md** | Contrat design↔code partagé | — |

**Hébergement** : Render + Supabase (indépendant de ce flux design→code).
