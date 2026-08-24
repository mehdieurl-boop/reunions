# Journal des versions

## 1.4.1

**Correctif du contrat JSON : `DENOISE_ELEVE` se fonde sur le débruitage réellement appliqué**

Relevé par la revue du contrat (issue #1). L'avertissement était calculé à partir de
`settings.denoise` — le curseur de la chaîne écoute — alors qu'il doit refléter le fichier
livré à l'aval :

- profil `leger` avec `transcribe_denoise=80` : aucun avertissement n'était émis ;
- préréglage d'écoute au-dessus de 75 avec un export transcription resté à 0 : un faux
  avertissement était émis.

Le constructeur du rapport reçoit désormais le débruitage effectivement appliqué à l'export
transcription, et `debruitage_transcription` / `chaine_transcription` sont produits par le
constructeur lui-même plutôt que rajoutés après coup. Deux tests couvrent exactement les deux
cas relevés, plus une vérification de bout en bout sur les trois configurations.

## 1.4.0

**L'export transcription a désormais sa propre chaîne, beaucoup plus légère**

Décidé après le premier essai A/B réel (issue #1) : au préréglage complet avec débruitage 60,
la transcription du fichier nettoyé était **nettement moins fidèle que celle de la source** —
31 segments au lieu de 22, substitutions changeant le sens, nombres dégradés, fragment
parasite. Le problème n'était pas la conservation des attaques, corrigée en 1.2.0.

L'explication tient en une phrase : un moteur de reconnaissance n'est pas une oreille. Il est
entraîné sur de l'audio réel, non traité, et le débruitage spectral lui présente des artefacts
qu'il n'a jamais rencontrés — un fichier plus propre pour un humain peut être plus difficile
pour la machine. La fragmentation accrue en est la signature.

- Nouveau réglage `transcribe_profile` : **`leger` par défaut**, ou `complet` pour retrouver
  l'ancien comportement.
- La chaîne légère ne garde que ce qui retire de la pollution sans porter d'information :
  coupe-grave, réjecteur de ronflement secteur, compression douce (2:1) pour rapprocher les
  intervenants lointains, limiteur, calage de sonie. **Pas de débruitage spectral, pas de
  désesseur, pas d'expandeur, aucune coloration.**
- `transcribe_denoise` (0 par défaut) permet de réintroduire du débruitage sur ce seul export,
  pour ceux qui veulent le mesurer.
- La version écoute conserve la chaîne complète : elle s'adresse à des oreilles humaines.
- Alignement vérifié : la sortie fait toujours exactement le même nombre d'échantillons que la
  source, quelle que soit la chaîne.

**Corrections du rapport JSON demandées dans l'issue #1**

- `VOIX_FAIBLE` est scindé en deux : `CONTRASTE_PAROLE_BRUIT_FAIBLE` quand l'écart
  parole/bruit passe sous 15 dB, et `VOIX_FAIBLE` réservé à un niveau de parole absolu trop
  bas (sous −40 dBFS). Ce sont deux situations différentes.
- Une segmentation ne casse plus la chronologie : `horodatages_preserves` reste vrai et une
  table `segments` donne le décalage source de chaque fichier. Seul le raccourcissement des
  silences force `false` et `CHRONOLOGIE_MODIFIEE`.
- `retard_origine: "constante_chaine"` précise que les 5 ms ne sont pas une mesure par fichier.
- Le rapport indique la chaîne employée et son débruitage.

## 1.3.0

**Rapport JSON de nettoyage**

Format figé avec Verbatim (issue #1). Écrit à côté de l'export transcription, sous le nom
`<source>_nettoyage.json`.

- Identification : `schema_version`, `outil`, `outil_version`, `preset` (reconnu
  automatiquement si les curseurs correspondent encore à un préréglage, sinon `null`).
- Fichiers : **noms de base uniquement, jamais de chemin absolu** — le rapport peut être
  joint à un échange sans rien révéler de l'arborescence.
- Chronologie : `duree_source_s`, `duree_sortie_s`, `ecart_duree_ms`, `retard_estime_ms`
  (5 ms, mesuré), `horodatages_preserves`.
- Mesures : plancher de bruit avant et après, niveau de parole, ronflement secteur, sonie,
  gain appliqué, canaux source et traités, `format_audio`.
- Avertissements structurés `code` / `niveau` / `message` : `DENOISE_ELEVE` au-delà de 75,
  `VOIX_FAIBLE` sous 15 dB d'écart parole/bruit, `SILENCES_RACCOURCIS`,
  `CHRONOLOGIE_MODIFIEE`, `FICHIER_SEGMENTE`.
- 14 tests, dont un qui vérifie qu'aucun chemin absolu ne se glisse dans le rapport.

Au passage : le numéro de version était resté à 1.1.1 malgré la sortie 1.2.0.

## 1.2.0

**Les débuts de mots ne sont plus rabotés par le débruiteur**

Signalé par le cadrage d'intégration avec Verbatim (issue #1), mesuré, puis corrigé.

- Le masque du débruiteur spectral était lissé de façon **symétrique** dans le temps.
  Au démarrage d'un mot, il restait fermé par le silence qui précédait et mettait deux à
  trois trames à s'ouvrir. Mesure sur 44 prises de parole : **−5,4 dB en moyenne sur les
  50 premières millisecondes**, pire cas −15,7 dB, 34 débuts sur 44 au-delà de 3 dB.
- Ni la porte de bruit ni le compresseur n'étaient en cause : désactivés l'un après
  l'autre, la mesure ne bougeait pas ; débruitage désactivé, elle tombait à −0,55 dB.
- Le lissage temporel ne regarde désormais que **vers l'avant** ([t, t+8]) : le masque est
  déjà ouvert quand la voix arrive. Résultat : **−1,42 dB en moyenne**, 12 débuts sur 44
  au-delà de 3 dB, pour environ 1 dB de bruit de fond en moins bien.
- Un retour lent (masque maintenu ouvert après la parole) a été essayé et écarté : 3 dB de
  bruit de fond perdus sans bénéfice sur les attaques. C'est noté dans le code.
- Test de non-régression ajouté : `tests/test_dsp.py` compare la tête d'une salve à son
  corps ; le lissage centré échoue à ce test.

## 1.1.1

**Correctifs Windows**

- La sortie console est forcée en UTF-8 : sans cela, les tests et la ligne de commande
  s'arrêtaient sur une `UnicodeEncodeError` dès le premier caractère « ✓ » ou « █ »,
  la console Windows utilisant la page de code 1252.
- Bit d'exécution rétabli sur `Demarrer_Mac_Linux.command` : perdu lors d'une modification
  via l'éditeur web de GitHub, il empêchait le lancement par double-clic sous macOS et Linux.
- Variables `PYTHONUTF8` et `PYTHONIOENCODING` posées dans l'intégration continue.

## 1.1.0

**Vérification du moteur sur la machine de l'utilisateur**

- Bouton *Vérifier sur cette machine* dans le panneau Installation.
- Fabrique un extrait parlé avec la voix de synthèse du système (Windows SAPI, `say` sous
  macOS, espeak sous Linux) : aucun fichier de référence n'est embarqué.
- Mesure le taux d'erreur sur les mots (avec distinction substitutions / omissions /
  insertions), la vitesse réelle en facteur temps réel, et le nombre de mots inventés sur
  15 secondes de silence bruité.
- Verdict en clair, avec la conduite à tenir selon le résultat.
- Dégradation propre si le système n'a pas de voix française : les autres mesures sont
  quand même rendues.

## 1.0.0

Première version publiée.

**Nettoyage audio**
- Chaîne complète : coupe-grave, réjecteurs secteur avec détection automatique 50/60 Hz,
  débruitage spectral, égalisation adoucissante, expandeur, désesseur, compresseur, limiteur.
- Calage de sonie ITU-R BS.1770-4, mesuré en flux.
- Traitement par blocs de 30 s avec 1 s de contexte : mémoire constante, pas de couture audible.
- Deux exports : écoute (−16 LUFS) et transcription (WAV mono 16 kHz, −20 LUFS).
- Quatre préréglages, aperçu A/B de 20 secondes à volume égalisé.

**Transcription**
- faster-whisper en local, modèles `tiny` à `large-v3`.
- Champ de vocabulaire (noms propres, sigles).
- Identification des intervenants : méthode intégrée MFCC + regroupement, ou pyannote.audio.
- Livrables : compte rendu Word, verbatim texte, sous-titres SRT, données JSON.
- Relevé automatique par règles : décisions, actions avec porteur et échéance, questions
  ouvertes, montants, déroulé, temps de parole.
- Synthèse rédigée optionnelle via un modèle local (Ollama), détecté automatiquement.

**Interface**
- Tout se pilote depuis la page : installation des composants, téléchargement des modèles,
  jeton HuggingFace, choix des dossiers.
- Dossier surveillé : traitement automatique des nouveaux enregistrements.
- Réglages mémorisés sur le disque.

**Vérification**
- 14 tests du traitement du signal, 39 tests de la chaîne de transcription.
- Mesure avant/après sur un échantillon bruité reproductible.
- Intégration continue sur macOS, Windows et Linux.
