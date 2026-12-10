# BPI Read-only Control Center

Ce module ajoute une surveillance séparée du scanner de production. Il ne modifie ni les prédictions, ni les archives, ni les fichiers anti-doublons, ni les notifications en attente.

## Vérifications

- Cloudflare : présence des Workers `bpi-external-scheduler` et `bpi-monitor`, handlers publiés et Cron Triggers configurés.
- GitHub Actions : 10 dernières exécutions du scanner BPI.
- Telegram : validité du bot via `getMe` uniquement (aucun message envoyé).
- Supabase/PostgreSQL : nombre de lignes de `public.bpi_predictions` avec une transaction SQL explicitement en lecture seule.

Le rapport est publié dans le résumé de l'exécution et comme artifact GitHub pendant 7 jours. Les valeurs des secrets ne sont jamais écrites dans le rapport.

## Activation

Dans **Settings → Secrets and variables → Actions**, ajouter :

- `CLOUDFLARE_API_TOKEN` : token API Cloudflare en lecture seule, avec la permission de compte **Workers Scripts Read** (ne pas utiliser Global API Key).
- `CLOUDFLARE_ACCOUNT_ID` : identifiant du compte Cloudflare.

Les secrets déjà présents `TELEGRAM_BOT_TOKEN` et `DATABASE_URL` sont réutilisés uniquement pour les vérifications sans écriture. Le workflow utilise le `GITHUB_TOKEN` éphémère avec permissions `actions: read`, `contents: read`.

Le token Cloudflare n'est pas nécessairement autorisé à lire les logs d'exécution : cette première version contrôle le déploiement et la configuration Cron, pas le flux Tail/logs en temps réel. Cette limite est explicitement signalée et ne doit pas être confondue avec la preuve qu'un Cron s'est effectivement exécuté.

## Lancement

Le workflow se lance manuellement depuis l'onglet Actions (**BPI read-only control center**) ou automatiquement toutes les 15 minutes. Après ajout des deux secrets Cloudflare, lancer une exécution manuelle et examiner son résumé.

## Sécurité

- Aucune requête d'écriture vers Cloudflare, GitHub, Telegram ou Supabase.
- Aucun appel Telegram `sendMessage`.
- Aucun déclenchement du scanner.
- Aucun changement au Worker existant.
- Aucun accès aux tables d'archives non nécessaires.
