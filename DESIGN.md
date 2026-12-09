# DESIGN.md — Vesper · Studio vidéo

> **Source of truth** pour le design de l'interface Vesper.
> Ce fichier est lu **à la fois par Stitch** (qui génère les écrans) **et par Antigravity**
> (qui génère le code). Ne jamais décrocher le code `static/` de ce document.
> Updated : 2026-12-09

## Visual Theme & Atmosphere

**Studio vidéo élégant, minimal, « pro mais accessible ».**
Interface dense en informations, mais calme : fond sombre profond, hiérarchie claire,
accents lumineux discrets. Ambiance « outil de création » (comme un éditeur vidéo moderne),
pas « site marketing ».

- Fond profond (noir / gris très clair selon le mode)
- Cartes aux bords doux, ombres légères, transparence légère (glassmorphism léger)
- Accent : un **éclat bleu-violet** (`rgba(150,160,255,.16)`) en glow de fond
- Boutons principaux pleins, secondaires en transparence
- Couleurs sémantiques strictes : succès / erreur immédiatement identifiables

## Color Palette & Roles

### Mode DARK (défaut — `theme-color #000000`)
| Rôle | Token | Valeur |
|---|---|---|
| Background | `--bg` | `#000000` |
| Surface (carte) | `--th` | `rgba(255,255,255,.2)` |
| Surface flottante (sidebar) | `--sb` | `rgba(8,8,10,.62)` |
| Texte principal | `--fg` | `#f5f5f7` |
| Texte secondaire | `--mu` | `#9a9aa2` |
| Ligne / bordure | `--ln` | `rgba(255,255,255,.13)` |
| Accent / CTA | `--ac` | `#fff` (sur fond noir) |
| Texte sur accent | `--on` | `#000` |
| Succès | `--ok` | `#30d158` |
| Erreur | `--er` | `#ff453a` |
| Glow accent | `--gl` | `rgba(255,255,255,.3)` |
| Filtre / survol | `--fl` | `rgba(255,255,255,.07)` |

### Mode LIGHT
| Rôle | Token | Valeur |
|---|---|---|
| Background | `--bg` | `#f2f2f4` |
| Surface (carte) | `--th` | `#fff` |
| Surface flottante (sidebar) | `--sb` | `rgba(246,246,248,.72)` |
| Texte principal | `--fg` | `#0b0b0d` |
| Texte secondaire | `--mu` | `#5f5f66` |
| Ligne / bordure | `--ln` | `rgba(0,0,0,.1)` |
| Accent / CTA | `--ac` | `#0b0b0d` |
| Texte sur accent | `--on` | `#fff` |
| Succès | `--ok` | `#1f8a3b` |
| Erreur | `--er` | `#d70015` |
| Glow accent | `--gl` | `rgba(0,0,0,.22)` |
| Filtre / survol | `--fl` | `rgba(0,0,0,.05)` |

**Glow d'ambiance (fonctionnel, représentatif) :**
`radial-gradient(55% 45% at 85% -5%, rgba(150,160,255,.16), transparent 70%)`

## Typography Rules

- **Font de corps :** système natif (sans-serif) → `font-family: inherit` (Inter ou équivalent système)
- **Titres (`h2`) :** `font-size:11px; font-weight:500; letter-spacing:.16em; text-transform:uppercase; color:var(--mu)`
  → lettres spacées, petites, en majuscules, couleur secondaire (étiquettes d'étape)
- **H1 principal :** gros, poids 700, couleur `--fg`
- **Intertitres d'étape :** `h2` avec `margin:0 0 14px`
- **Petit texte / indice :** `font-size:12px; color:var(--mu)`
- **Boutons :** `font-size:15px; font-weight:500`

## Spacing & Layout

- **Conteneur :** `padding:22px 14px` (écran mobile centré, max ~640px)
- **Bordures de carte :** `border-radius` généreux (~16–20px), `box-shadow: var(--sh)`
- **Ombre carte :** `0 1px 0 rgba(255,255,255,.05) inset, 0 24px 60px rgba(0,0,0,.55)` (dark)
- **Hauteur de touche :** `min-height:44px` (boutons, cibles tactiles)
- **Gap entre sections :** ~14–22px

## Components (motifs)

### Boutons
- `.btn` : fond translucide, bordure légère, survol `color-mix(in srgb, var(--fg) 10%, transparent)`
- `.btn.pri` (principal) : fond `var(--ac)`, texte `var(--on)`, survol `box-shadow:0 8px 40px var(--gl)`

### Cartes
- Fond `var(--th)`, bordure `var(--ln)`, survol `transform:translateY(-1px)` + bordure plus franc

### Formulaires
- Inputs/textarea : fond `var(--fi, rgba(255,255,255,.07))`, bordure transparente, focus `border-color:var(--fg)`
- Placeholder : `color:var(--mu); opacity:.7`

### Étiquettes d'étape (h2)
- Toujours `text-transform:uppercase; letter-spacing:.16em; font-size:11px; color:var(--mu)`

## Pages / Écrans de Vesper (à maintenir)

L'interface est un **assistant multi-étapes** (« wizard ») :
1. **Étape 1 — Source** : saisie de l'idée / URL / source
2. **Étape 2 — Édition** : réglages de montage
3. **Ton idée** : champ de texte principal
4. **Source** : sélection des sources
5. **Référence & Réglages** : style de référence + options
6. **Travaux RsT en cours** : état des jobs (liste, statuts)
7. **Vidéos trouvées par RsT** : résultats
8. **Historique** : vidéos produites

Chaque écran respecte la palette, la typographie et les composants ci-dessus.

## Règles de maintien

- **Ne pas** inventer de nouvelles couleurs : utiliser les tokens CSS existants (`var(--*)`)
- **Respecter** le mode dark par défaut et le mode light
- **Toutes les couleurs sémantiques** passent par `--ok` / `--er`
- Le code réel vit dans `static/styles.css`, `static/index.html`, `static/main.js`
- Ce `DESIGN.md` est le contrat : Stitch génère des écrans **dans ce style**, Antigravity
  traduit ces écrans en code **dans ce style**.
