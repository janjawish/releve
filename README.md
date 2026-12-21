# Relevé

**Tes réunions s'écrivent toutes seules, sur ton PC.** Relevé transcrit ce que tu dis et ce que tu entends dans Meet, Teams, Zoom ou Discord, sans robot invité dans l'appel et sans envoyer ta voix sur Internet.

[**Télécharger pour Windows**](https://github.com/janjawish/releve/releases/latest/download/Releve.zip) · [Installation](#installation) · [Guide complet](LISEZ-MOI.md) · [Nouveautés](https://github.com/janjawish/releve/releases)

![Relevé pendant une réunion : la transcription, une question posée avec sa réponse, une contradiction et un fait à vérifier](docs/reunion.png)

## Pourquoi Relevé

- **Ta voix reste chez toi.** L'audio est transcrit sur ton PC par [Handy](https://github.com/cjpais/Handy), puis effacé.
- **Aucun robot dans l'appel.** Relevé écoute ton micro et la sortie son de Windows : il marche avec n'importe quelle application.
- **Tu vois qui parle.** Un tracé en direct sépare ta voix de celle des participants, et te prévient si un micro est muet.
- **Rien à payer en plus.** Pas de compte Relevé ni de clé API. L'assistant, facultatif, passe par ton abonnement ChatGPT ou Claude, ou par un modèle local.

## Un assistant qui suit la conversation

| Pendant la réunion | Après la réunion |
|---|---|
| Repère les questions qu'on te pose et propose une réponse | Extrait décisions, actions, responsables et échéances |
| Signale les contradictions | Mesure le temps de parole |
| Vérifie un fait sur le web, sources à l'appui | Répond à tes questions sur toute la transcription |
| Résume les 5 dernières minutes | Exporte le tout en `.txt` |
| Reformule ton idée en phrase à dire | |
| Retrouve un passage avec Ctrl+F | |

![Relevé après une réunion : le bilan avec les décisions, les actions et le temps de parole](docs/bilan.png)

### Conçu pour ne rien inventer

Une décision ou une action sans passage source est écartée. Chaque horodatage cité existe vraiment, et un clic t'y emmène. Une vérification ne cite que des pages réellement trouvées ; sinon, elle répond « Non vérifié ». Une IA peut quand même mal comprendre : garde un œil sur la source.

## Installation

Il te faut Windows 10 ou 11, et une dizaine de minutes la première fois.

**1. Installe Python et Handy** depuis PowerShell :

```powershell
winget install -e --id Python.Python.3.12
```

```powershell
winget install -e --id cjpais.Handy
```

**2. Ouvre Handy** et télécharge un modèle qui comprend le français, par exemple Whisper Small.

**3. Télécharge [Releve.zip](https://github.com/janjawish/releve/releases/latest/download/Releve.zip)**, décompresse-le dans un dossier à toi (pas `Program Files`) et double-clique sur `Lancer.bat`.

Windows peut afficher un avertissement, car l'application n'est pas signée. Ensuite, choisis ton micro et la sortie son de l'appel, préviens les participants, et démarre.

**Mises à jour :** Relevé te prévient au démarrage quand une version sort. Un clic sur **Mettre à jour** suffit, tes réglages sont conservés.

## Confidentialité

| | Où ça va |
|---|---|
| Audio | Reste sur ton PC, effacé après transcription. Un extrait en échec est gardé en local pour que tu puisses le récupérer. |
| Transcription | Reste en mémoire, jusqu'à ce que tu l'exportes. |
| Assistant désactivé | Aucun texte n'est envoyé. |
| Assistant Codex ou Claude Code | Le texte et ton contexte sont envoyés à OpenAI ou Anthropic, après ton accord à chaque réunion. |
| Assistant Ollama | Tout reste sur ton PC, sans vérification web. |

Préviens toujours les participants : selon le pays, transcrire une réunion peut exiger leur accord.

## Bon à savoir

- Le texte arrive par passages de 8 à 16 secondes, plus lentement sur un PC modeste.
- Les voix distantes sont regroupées sous « Participants » : Relevé ne les distingue pas par personne.
- Un casque évite que la voix des autres revienne dans ton micro.

## Sous le capot

Python et Tkinter, trois dépendances (NumPy, SciPy, PyAudioWPatch). Pour lancer les tests, après un premier démarrage :

```powershell
.venv\Scripts\python.exe -m unittest
```

Le fonctionnement détaillé et la publication d'une version sont expliqués dans [LISEZ-MOI.md](LISEZ-MOI.md). Un bug, une idée ? [Ouvre une issue](https://github.com/janjawish/releve/issues).

Relevé est un projet indépendant, sans lien avec les auteurs de Handy.
