# Verbatim 0.1.8 — référence expérimentale

Ce dossier conserve le code source d'une ancienne application Windows de transcription
utilisant l'API OpenAI. Il est publié uniquement pour permettre une revue comparative avec
la chaîne locale du dépôt `reunions`.

## État connu

Cette version n'est pas recommandée pour une transcription complète. Sur un véritable
enregistrement de réunion en français, elle a produit des passages en anglais, des
hallucinations et des répétitions. Des essais hors ligne avec Whisper `large-v3-turbo` et
`large-v3` ont supprimé la dérive vers l'anglais, mais la fidélité lexicale est restée
insuffisante sur l'échantillon testé et `large-v3` a encore répété une courte phrase.

Les mesures comparatives étaient calculées face à un compte rendu humain édité, et servent
donc uniquement à comparer les moteurs entre eux, pas à annoncer un taux d'erreur absolu.

## Pourquoi conserver ce code

- relire le découpage des longs fichiers et la préparation audio ;
- comparer la gestion des horodatages et des intervenants ;
- conserver les tests de garde-fous contre les répétitions et la mauvaise langue ;
- réutiliser, après revue, l'interface Windows, les exports et le stockage local.

## Confidentialité

Aucun enregistrement, aucune transcription réelle, aucun chemin utilisateur, aucune clé API,
aucun historique et aucun modèle téléchargé ne sont inclus. Le glossaire métier d'origine a
été remplacé par des exemples génériques.

## Coût et réseau

Les tests sont hors ligne. L'application elle-même effectue des appels API payants lorsqu'un
utilisateur confirme une transcription. Ne jamais lancer ces appels dans la CI ni pendant une
revue automatique.

La licence GPL-3.0 du dépôt racine s'applique à ce dossier.
