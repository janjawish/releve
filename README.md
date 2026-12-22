# Relevé

**Tes réunions s'écrivent toutes seules, sur ton PC.** Relevé transcrit ce que tu dis et ce que tu entends dans Meet, Teams, Zoom ou Discord, sans robot invité dans l'appel et sans envoyer ta voix sur Internet.

[**Télécharger pour Windows**](https://github.com/janjawish/releve/releases/latest) · [Installation](#installation) · [Guide complet](LISEZ-MOI.md) · [Nouveautés](https://github.com/janjawish/releve/releases)

![Relevé pendant une réunion : la transcription, une question posée avec sa réponse, une contradiction et un fait à vérifier](docs/reunion.png)

## Pourquoi Relevé

- **Ta voix reste chez toi.** L'audio est transcrit sur ton PC par le [moteur utilisé par Handy](https://github.com/handy-computer/transcribe.cpp), puis effacé.
- **Aucun robot dans l'appel.** Relevé écoute ton micro et la sortie son de Windows : il marche avec n'importe quelle application.
- **Tu vois qui parle.** Les voix distantes sont distinguées et tu peux leur donner des noms.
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

Sur Windows 10 ou 11 x64, lance **Releve-Setup.exe**, **Releve-Portable.exe** ou extrais le ZIP puis lance l’exécutable. Python et le moteur de Handy sont inclus. Au premier démarrage, Relevé télécharge et vérifie le modèle de transcription (335 Mo). La transcription fonctionne ensuite hors ligne.

**Mises à jour.** Les distributions signées téléchargent les nouvelles versions en arrière-plan. Relevé vérifie l’éditeur avant de mettre à jour l’exécutable à la fermeture. Le modèle et les réunions restent dans ton profil Windows.

## Code signing policy

Le projet sollicite une signature gratuite fournie par [SignPath.io](https://about.signpath.io/), avec un certificat de la [SignPath Foundation](https://signpath.org/). La signature de chaque version requiert une approbation manuelle. [Jan Jawish](https://github.com/janjawish), mainteneur du dépôt, assure la revue et l’approbation des publications. Le workflow vérifie les signatures avant la mise en ligne.

## Confidentialité

| | Où ça va |
|---|---|
| Audio | Reste sur ton PC, effacé après transcription. Un extrait en échec est gardé en local pour que tu puisses le récupérer. |
| Transcription, contexte et passages PDF | Enregistrés avec chaque réunion dans ton historique, protégés par Windows pour ton compte. |
| Assistant désactivé | Aucun texte n'est envoyé. |
| Assistant Codex ou Claude Code | Le texte et ton contexte sont envoyés à OpenAI ou Anthropic, après ton accord à chaque réunion. |
| Assistant Ollama | Tout reste sur ton PC, sans vérification web. |

Préviens toujours les participants : selon le pays, transcrire une réunion peut exiger leur accord.

## Bon à savoir

- **Historique** (Ctrl+O) retrouve une réunion ou un passage enregistré. **Fenêtre flottante** (Ctrl+M) garde le texte visible au-dessus de l’appel.
- **Contexte et IA** accepte des PDF textuels. Le modèle reçoit les extraits qui correspondent à ta demande.
- Le texte arrive par passages. Les voix qui se chevauchent peuvent être mal attribuées.
- Un casque évite que la voix des autres revienne dans ton micro.

## Sous le capot

Python et Tkinter, NumPy, PyAudioWPatch, sherpa-onnx et pypdf. Pour lancer les tests, après un premier démarrage :

```powershell
.venv\Scripts\python.exe -m unittest
```

Le fonctionnement détaillé et la publication d'une version sont expliqués dans [LISEZ-MOI.md](LISEZ-MOI.md). Un bug, une idée ? [Ouvre une issue](https://github.com/janjawish/releve/issues).

Relevé est un projet indépendant, sans lien avec les auteurs de Handy.
