# Relevé

Relevé transcrit les réunions sur Windows avec **le moteur local de Handy**. Un assistant facultatif propose des phrases courtes à dire pendant la réunion.

## Installer sur un PC Windows

1. Sur Windows 10 ou 11 x64, lance `Releve-Setup.exe` pour retrouver Relevé dans le menu Démarrer. Tu peux aussi exécuter `Releve-Portable.exe` directement, ou le lancer après extraction de `Releve.zip`. Les trois formats incluent Python et le moteur de transcription.
2. Au premier lancement en ligne, Relevé télécharge et vérifie par SHA-256 le modèle multilingue **Cohere Transcribe 2 Nano Q4_K_M** (335 Mo). Si la connexion est interrompue, clique sur **Actualiser** pour réessayer. Une fois le modèle prêt, la transcription est utilisable hors ligne.
3. Vérifie le micro et la sortie audio affichés. Informe les participants, coche la confirmation et démarre la réunion. F9 démarre ou arrête la capture.
4. Après l’arrêt, attends les derniers passages. Tu peux les copier ou les exporter en texte UTF-8. Relevé les conserve aussi dans l’historique chiffré.

## Fonctionnement

Relevé intègre [transcribe.cpp 0.6.0](https://github.com/handy-computer/transcribe.cpp/releases/tag/v0.6.0), le moteur utilisé par Handy 0.10.3. Relevé charge le modèle local au début de la capture et le partage entre les extraits, puis le libère à la fin de la réunion. Le moteur fonctionne sur le CPU avec chargement par mémoire mappée. Le moteur Handy installé séparément reste utilisable depuis le code source en développement.

Le micro et la sortie Windows sont captés séparément via WASAPI. Les extraits sont découpés à une pause de parole, généralement à partir de trois secondes. Les passages audio préparés pour la transcription sont effacés après succès. Un extrait en échec reste dans le dossier temporaire de l’utilisateur, puis est nettoyé après sept jours.

« Moi » correspond au micro. Sur la sortie Windows, Relevé distingue les interlocuteurs par similarité de voix. Tu peux attribuer des noms avec **Qui parle ?**. Les chevauchements et les interventions très brèves peuvent être mal attribués. La sortie Windows inclut les notifications et les autres sons audibles.

Le modèle de transcription est conservé dans `%LOCALAPPDATA%\Releve\modeles`, avec un dossier par empreinte. Il provient du [catalogue publié avec Handy 0.10.3](https://github.com/cjpais/Handy/blob/v0.10.3/src-tauri/src/catalog/catalog.json) et sa révision est épinglée. Les poids sont distribués sous licence Apache 2.0. Les licences du moteur et de ses dépendances accompagnent les paquets. Relevé utilise sa propre interface et ses propres réglages.

## Historique et fenêtre flottante

- La transcription est sauvegardée pendant la réunion et à son arrêt dans `%LOCALAPPDATA%\Releve\reunions`. Windows protège les réunions avec DPAPI pour ton compte. Les exports .txt sont lisibles comme tout fichier texte.
- **Historique** ou Ctrl+O ouvre les réunions sauvegardées. Tu peux rechercher dans leur texte, ouvrir un résultat ou supprimer la réunion sélectionnée. Les noms attribués aux voix et le bilan sont également sauvegardés. Les empreintes vocales restent en mémoire pendant la capture.
- Ctrl+M ouvre la fenêtre flottante au-dessus de l’appel. F9 démarre ou arrête la capture, Ctrl+J ouvre l’assistant, Ctrl+S exporte et F1 affiche les raccourcis.

## Assistant

1. Clique sur **Assistant**, puis **Contexte et IA**. Indique ton nom, ton rôle, le projet et les objectifs : ton nom sert à reconnaître les questions qui te sont adressées.
2. Ajoute au besoin un PDF avec **Ajouter un PDF**. Relevé lit son texte localement et joint les passages pertinents aux demandes à l’IA. Les PDF scannés demandent une extraction de texte préalable.
3. Choisis l’un de ces clients installés sur Windows.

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
- Le temps de parole est estimé par voix, pauses exclues. **Qui parle ?** permet de nommer ou de réunir des voix.
- **Demander** répond à partir de la transcription complète.

### Garde-fous

- Un horodatage cité est cliquable et doit exister dans la transcription. Sans passage source, une décision, une action ou une contradiction est écartée. Un responsable ou une échéance dont les mots n’ont pas été prononcés devient « non précisé ».
- Une vérification ne cite que des pages réellement renvoyées par la recherche web. Sans source, elle répond « Non vérifié ». Elle demande Codex ou Claude Code.
- Une IA peut tout de même mal comprendre un passage : clique sur l’horodatage avant de t’appuyer dessus.
- Pour économiser les tokens, Auto n’envoie que les nouveaux passages et une courte mémoire, et un résumé ou un bilan déjà fait est réaffiché tant que rien n’a changé. Les questions analysent des passages correspondant à la demande et les échanges récents. Le bilan reste la lecture la plus large.
- Un modèle Ollama lit au plus 9 000 caractères : au-delà, Relevé indique à partir de quel moment il a lu.

Relevé utilise la connexion enregistrée dans le client choisi, sans clé API. Avec Codex et Claude Code, il demande ton accord à chaque réunion avant d’envoyer du texte. L’audio reste sur le PC.

Clique sur **Appliquer** dans **Contexte et IA** pour enregistrer le contexte et les passages des PDF avec la réunion, même avant d’enregistrer l’audio. Relevé rouvre la dernière réunion utilisée au démarrage. **Nouvelle réunion** ouvre un contexte vide et l’**Historique** permet de retrouver une autre réunion par son contexte ou sa transcription. Les réunions sont chiffrées dans le profil Windows de ce PC.

## Mises à jour

Les trois formats partagent la mise à jour par le portable signé. Relevé consulte GitHub Releases par HTTPS, vérifie la taille et le SHA-256 publiés, puis valide la signature Authenticode et l’empreinte du certificat éditeur intégrée à la compilation. Chaque version porte son numéro dans l’exécutable. Sans éditeur configuré ou en cas de signature invalide, la mise à jour est refusée.

L’application cherche une mise à jour au démarrage et toutes les six heures en dehors des réunions. Elle prépare le téléchargement, puis remplace l’exécutable à la fermeture. Elle conserve le modèle local, les réunions, leur contexte et les réglages. Si la nouvelle version ne confirme pas son démarrage, l’ancienne est restaurée. L’exécutable est téléchargé en entier, avec réutilisation d’une copie locale déjà vérifiée.

Si tu utilises un paquet de test non signé, installe une fois une version signée de Relevé depuis [GitHub Releases](https://github.com/janjawish/releve/releases). Les mises à jour suivantes arrivent directement sur chaque PC qui utilise la version signée.

### Construire et publier une version

Avec Python 3.12 x64, Inno Setup 7 et les dépendances du projet, installe PyInstaller 6.22.3 puis lance `build.ps1`. Le script vérifie les empreintes des composants téléchargés. Les trois résultats sont dans `dist`. Les builds locaux sans certificat sont des paquets de test et n’activent pas les mises à jour.

GitHub Actions exécute les tests et Gitleaks, Semgrep OSS et Trivy. Pour publier, le dépôt utilise l’environnement `release-signing` sur la branche `main`. Une fois le projet admis par SignPath Foundation, ajoute le secret `SIGNPATH_API_TOKEN` dans cet environnement et les variables `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_SIGNING_POLICY` et `RELEVE_PUBLISHER_SHA256` au niveau du dépôt. Cette dernière contient l’empreinte SHA-256 du certificat signataire, utilisée par la compilation et la publication. Les DLL natives redistribuables proviennent du dossier REDIST de Visual Studio dans la compilation publique.

Dans SignPath, relie le projet au système de build GitHub.com approuvé et crée deux configurations d’artefacts, `portable` pour `Releve-Portable.exe` et `setup` pour `Releve-Setup.exe`. Utilise le XML suivant et remplace le nom du fichier pour la configuration `setup`.

```xml
<artifact-configuration xmlns="http://signpath.io/artifact-configuration/v1">
  <parameters><parameter name="version" required="true" /></parameters>
  <zip-file>
    <pe-file path="Releve-Portable.exe" product-name="Releve"
             product-version="${version}" file-version="${version}">
      <authenticode-sign />
    </pe-file>
  </zip-file>
</artifact-configuration>
```

Le workflow demande l’approbation SignPath du portable, puis celle de l’installeur. Il vérifie les signatures, les métadonnées et le résultat de Microsoft Defender avant de publier les trois formats. [Conditions de SignPath Foundation](https://signpath.org/terms) · [Intégration GitHub](https://docs.signpath.io/trusted-build-systems/github)

## Tests et code

Pour la V2.4, la transcription a été exercée depuis le portable, l’installation et le ZIP dans un profil de test. Le portable a téléchargé le modèle une fois, puis les trois formats ont transcrit un extrait français avec un proxy de test inaccessible. Ce profil isole les données Relevé sur le PC hôte. La recette sur une installation Windows vierge reste à exécuter.


La distinction des voix a été mesurée hors ligne sur six enregistrements annotés, soit 3 h 04 du [corpus AMI](https://huggingface.co/datasets/diarizers-community/ami). Entre 84 % et 96 % du temps de parole évalué est associé à la bonne voix, selon la réunion, après appariement avec les annotations. La mesure porte sur la voix dominante par passage.

Le paquet Windows 2.3.0 a été installé et relancé par l’installeur. Une capture sur VB-CABLE avec Handy a produit huit passages de trois voix en 52 secondes. L’historique chiffré a été relu dans l’application. Un test de charge distinct avec 3 600 passages générés, représentant cinq heures, a mesuré environ 20 ms d’écriture et 190 ms pour afficher la réunion sauvegardée sur ce PC.

L’essai continu avec les enregistrements AMI diffusés via VB-CABLE a été arrêté proprement après 58 min 48 s. Handy a produit 553 passages sans échec, et l’archive relue correspond au résultat complet. Le retard médian entre la fin d’un passage et son affichage était de 1,8 s, avec un 95e percentile de 10,5 s.

`app.py` : interface Tkinter et gestion de la réunion.
`updater.py` : numéro de version, détection et installation des mises à jour.
`history.py` : historique chiffré. `voices.py` : distinction des voix. `documents.py` : lecture et recherche de passages PDF.

`theme.py` : couleurs, typographies, icônes et habillage de la fenêtre.
`engine.py` : enregistrement, conversion audio, appels Handy et export.
`assistant.py` : consignes, garde-fous et intégration des trois clients IA.
`test_engine.py`, `test_assistant.py`, `test_updater.py`, `test_app.py` : tests reproductibles du moteur, des mises à jour et du parcours complet (une fenêtre s’ouvre brièvement).

Une fois les dépendances installées :

```bat
.venv\Scripts\python.exe -m unittest -v
```
