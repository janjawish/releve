# Relevé

Relevé transcrit les réunions sur Windows avec **le moteur local de Handy**. Un assistant facultatif propose des phrases courtes à dire pendant la réunion.

## Installer sur un PC Windows

1. Installe Python 3.12 et Handy depuis PowerShell :

   ```powershell
   winget install -e --id Python.Python.3.12
   ```

   ```powershell
   winget install -e --id cjpais.Handy
   ```

   Sans winget : [Python 3.12](https://www.python.org/downloads/windows/) (avec le lanceur py) et [Handy v0.10.3 ou ultérieur](https://github.com/cjpais/Handy/releases/latest).
2. Télécharge `Releve.zip` depuis la [dernière version](https://github.com/janjawish/releve/releases/latest) et décompresse-le dans un dossier à toi (pas dans `Program Files`, où les mises à jour seraient bloquées).
3. Ouvre Handy. Télécharge un modèle multilingue compatible avec le français, par exemple Whisper Small si proposé. Dans les réglages de Handy, sélectionne « Français » ou « Auto » et désactive la traduction vers l'anglais si tu souhaites conserver la langue originale.
4. Double-clique sur `Lancer.bat`. Le premier démarrage crée un environnement Python local et installe les trois dépendances depuis PyPI. Les démarrages suivants ne nécessitent plus cette installation.
5. Relevé recherche Handy automatiquement. Si nécessaire, clique sur « Choisir Handy.exe » et sélectionne l’exécutable installé (pas le fichier d’installation). Clique sur « Actualiser » si tu viens d’installer un modèle. Sélectionne le modèle téléchargé.
6. Sélectionne ton vrai microphone et, pour le son de la réunion, le périphérique de sortie sur lequel tu entends tes interlocuteurs (par exemple ton casque, affiché comme périphérique loopback).
7. Informe les participants et coche la confirmation. Clique sur « Démarrer la réunion », puis ouvre la réunion Google Meet, Teams, Zoom, Discord, etc. Tu peux aussi lancer une vidéo de test avec la voix d’une personne, parler dans le micro et vérifier que les deux sources sont distinctes.
8. Pendant la réunion, un tracé montre en direct le son de chaque source : « Moi » au-dessus de l’axe, « Participants » en dessous. Si « aucun son » reste affiché alors que quelqu’un parle, arrête et change de source. Les premiers passages apparaissent dans le volet de transcription. Tu peux relire plus haut pendant la capture et cliquer sur « Aller à la fin » pour revenir aux derniers passages.
9. Clique sur « Arrêter la réunion » et attends que Handy traite les derniers extraits. Clique sur « Copier le texte » ou « Exporter en .txt » pour récupérer la transcription en texte UTF-8.

Tu n'as pas besoin de maintenir une touche de raccourci de Handy. Relevé déclenche directement sa commande de transcription.

## Fonctionnement

- Capture indépendante du microphone et du son de l'appareil de lecture Windows, via WASAPI loopback (PyAudioWPatch).
- Segmentation en extraits d'environ 8 à 16 secondes, interrompus à une pause quand possible. Un intervalle de silence peut aussi être traité au moment de se terminer. Les horodatages sont approximatifs.
- Chaque extrait est converti en WAV PCM, 16 kHz, mono, 16 bits, le format demandé par Handy.
- Un seul processus de transcription est actif à la fois, sans bloquer la capture. L'interface affiche les extraits en attente.
- Le texte est associé à sa source et réaffiché par ordre chronologique.
- Le fichier audio de chaque extrait est supprimé après traitement réussi. Si une transcription échoue, l'extrait reste dans un dossier temporaire local dont le chemin est affiché. Tu peux le récupérer puis le supprimer toi-même.
- Handy traite l’audio et produit la transcription sur ce PC. Il conserve ses propres réglages et journaux. Le téléchargement initial des modèles et dépendances nécessite Internet.

Le moteur est appelé avec :

```powershell
& "C:\chemin\vers\Handy.exe" --list-models --json
& "C:\chemin\vers\Handy.exe" --transcribe-file "extrait.wav" --model "ID_DU_MODELE" --json
```

L’intégration a été vérifiée contre le code source officiel de [Handy v0.10.3 (bd77b22)](https://github.com/cjpais/Handy/tree/v0.10.3), en particulier [cli.rs](https://github.com/cjpais/Handy/blob/v0.10.3/src-tauri/src/cli.rs) et [lib.rs](https://github.com/cjpais/Handy/blob/v0.10.3/src-tauri/src/lib.rs). Ce projet est un compagnon indépendant : le code de Handy n’est pas inclus ni modifié.

## Limites importantes

- Ce n'est pas encore un installateur .exe autonome : c'est une application à lancer depuis Windows avec Python et Handy.
- Le découpage est proche du direct, mais l'initialisation du modèle est répétée pour chaque extrait par le CLI de Handy. Sur un PC lent, le texte peut arriver avec du retard. Les mots au milieu d'une coupure peuvent être mal reconnus. Le compteur d'extraits en attente permet de voir ce retard.
- « Moi » et « Participants » décrivent les sources audio, pas une identification biométrique. Plusieurs voix distantes sont regroupées ; aucun nom n'est inventé. Pour une réunion en salle, toutes les voix captées par le micro seront étiquetées « Moi ». Utilise de préférence un casque pour éviter que les interlocuteurs reviennent également dans ton micro.
- Tout le son lu sur le périphérique choisi peut être capté, y compris notifications ou vidéos. Coupe les sons non pertinents. Le microphone peut aussi capter des bruits ambiants.
- La reconnaissance n'est pas parfaite : silence faible, chevauchements, bruit et accent peuvent entraîner des mots manquants ou des erreurs. Relevé ne conserve pas systématiquement l'audio original pour révision.
- Les réglages (sources, modèle, Handy, client IA) sont mémorisés dans `%LOCALAPPDATA%\Releve\reglages.json`, propre à chaque PC. Ni le contexte ni la transcription n’y sont écrits.
- La transcription n'est conservée durablement que si tu l'exportes. Évite de fermer sans exporter.
- Tests automatisés réalisés avec PCM synthétique, périphériques simulés et CLI de test. L'exécution du véritable moteur et la capture WASAPI restent à valider sur ton PC Windows.

## Assistant

1. Clique sur **Assistant**, puis **Contexte et IA**. Indique ton nom, ton rôle, le projet et les objectifs : ton nom sert à reconnaître les questions qui te sont adressées.
2. Choisis l’un de ces clients installés sur Windows.

   - **Codex**. Installe le [client Codex](https://learn.chatgpt.com/docs/cli), puis exécute `codex login` et connecte ton compte ChatGPT. Les suggestions utilisent les limites de ton forfait. [Codex avec un compte ChatGPT](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)
   - **Claude Code**. Installe [Claude Code](https://code.claude.com/docs/en/setup), puis exécute `claude auth login --claudeai`. Les suggestions passent par Claude Haiku et utilisent les limites de ton abonnement. [Utilisation avec un abonnement Claude](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan)
   - **Ollama (local)**. Lance [Ollama](https://docs.ollama.com/cli) sur ce PC et entre le nom d’un modèle préalablement téléchargé, tel qu’il apparaît dans `ollama list`. Relevé utilise l’instance locale sur le port standard `11434`. Tu peux [désactiver les fonctions cloud dans les réglages d’Ollama](https://docs.ollama.com/faq).

### Pendant la réunion

- **Auto** repère les questions posées (avec une réponse à dire), les contradictions et les affirmations à vérifier. Une question des participants déclenche une analyse sous 10 secondes environ, le reste attend au moins 35 secondes et assez de texte nouveau.
- **Résumer 5 min** résume les dernières minutes. **Proposer une idée** cherche une piste.
- Le champ **Question ou idée** sert à tout le reste : **Demander** (ou Entrée), **Reformuler** en phrase à dire, **Vérifier** sur le web. Champ vide, ces boutons utilisent le passage sélectionné dans la transcription.
- **Rechercher** (Ctrl+F) trouve un passage sans IA, sans tenir compte des accents ni des majuscules. Entrée et Maj+Entrée passent d’un résultat à l’autre.

### Après la réunion

- **Décisions et actions** extrait les décisions, les actions, les responsables et les échéances. Ce bilan est ajouté en tête de l’export.
- Le temps de parole s’affiche à côté de « Moi » et « Participants ». Il mesure le son réellement parlé, sans IA. Les voix distantes arrivent mélangées : elles ne peuvent pas être séparées par personne.
- **Demander** répond à partir de la transcription complète.

### Garde-fous

- Un horodatage cité est cliquable et doit exister dans la transcription. Sans passage source, une décision, une action ou une contradiction est écartée. Un responsable ou une échéance dont les mots n’ont pas été prononcés devient « non précisé ».
- Une vérification ne cite que des pages réellement renvoyées par la recherche web. Sans source, elle répond « Non vérifié ». Elle demande Codex ou Claude Code.
- Une IA peut tout de même mal comprendre un passage : clique sur l’horodatage avant de t’appuyer dessus.
- Pour économiser les tokens, Auto n’envoie que les nouveaux passages et une courte mémoire, et un résumé ou un bilan déjà fait est réaffiché tant que rien n’a changé. Chaque question à **Demander** relit toute la transcription.
- Un modèle Ollama lit au plus 9 000 caractères : au-delà, Relevé indique à partir de quel moment il a lu.

Relevé utilise la connexion enregistrée dans le client choisi, sans clé API. Avec Codex et Claude Code, il demande ton accord à chaque réunion avant d’envoyer du texte. L’audio reste sur le PC. Le contexte et les réponses restent en mémoire jusqu’à la fermeture, et tout sauf le contexte est effacé à chaque nouvelle réunion.

## Mises à jour

Au démarrage, Relevé demande à GitHub le numéro de la dernière version publiée. S’il y en a une plus récente, un bandeau propose **Mettre à jour** : Relevé télécharge `Releve.zip`, vérifie son empreinte SHA-256, remplace ses propres fichiers puis redémarre. Rien ne s’installe sans ton clic, ni pendant une réunion. En cas d’échec, les anciens fichiers sont remis en place.

Les réglages (`%LOCALAPPDATA%\Releve`), tes exports et l’environnement `.venv` ne sont pas touchés. Aucun compte ni jeton n’est nécessaire : le dépôt GitHub doit donc être **public**. Hors connexion, Relevé fonctionne normalement.

Un dossier qui contient `.git` (copie de développement) n’est jamais mis à jour, pour ne pas écraser ton travail.

### Publier une version

1. Change `VERSION` dans `updater.py` (par exemple `2.2.0`).
2. Commite et pousse sur `main`.

GitHub Actions lance les tests sous Windows puis publie la version avec son ZIP. Si les tests échouent, ou si le numéro n’a pas changé, rien n’est publié.

## Tests et code

`app.py` : interface Tkinter et gestion de la réunion.
`updater.py` : numéro de version, détection et installation des mises à jour.
`theme.py` : couleurs, typographies, icônes et habillage de la fenêtre.
`engine.py` : enregistrement, conversion audio, appels Handy et export.
`assistant.py` : consignes, garde-fous et intégration des trois clients IA.
`test_engine.py`, `test_assistant.py`, `test_updater.py`, `test_app.py` : tests reproductibles du moteur, des mises à jour et du parcours complet (une fenêtre s’ouvre brièvement).

Une fois les dépendances installées :

```bat
.venv\Scripts\python.exe -m unittest -v
```
