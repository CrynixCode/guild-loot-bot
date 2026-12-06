# Loot Split bot : règles pour toute mise à jour

Le bot tourne en vrai pour une guilde. **Une mise à jour ne doit JAMAIS faire perdre de données aux joueurs** :
liens Discord ↔ Albion (`links`, `link_history`), soldes (`balances`), historique (`transactions`), raids,
enchères, réglages. C'est la règle n°1, avant toute nouvelle fonction.

## Règles

- Ne jamais supprimer, remplacer, déplacer ou recréer `guilde.db` (ni en local, ni chez l'hébergeur).
  Ne jamais le mettre sur GitHub (il est dans `.gitignore`, le laisser).
- Changer la base seulement en ajoutant :
  - `CREATE TABLE IF NOT EXISTS` pour une nouvelle table ;
  - `ALTER TABLE ... ADD COLUMN ...` avec une valeur par défaut, seulement si la colonne manque
    (regarder `PRAGMA table_info`), pour qu'une vieille base marche toujours.
- Jamais de `DROP TABLE`, de colonne renommée ou supprimée, ni de changement de clé (`user_id` = compte
  Discord, `player_id` = Id Albion) sur une table qui contient des données.
- Le solde reste rangé sur le compte Discord (`user_id`), jamais sur le personnage.
- Seules les commandes officiers prévues pour ça effacent des données (`/joueur supprimer`, `/raid supprimer`,
  `/enchere reset`, avec `confirmer`). N'en ajouter aucune autre sans que l'utilisateur le demande.
- Avant chaque push : ouvrir une **copie** de la vraie base avec le nouveau code, et vérifier que le nombre de
  liens, la somme des soldes et le nombre de transactions sont les mêmes avant et après.
- Au démarrage, le bot fait une sauvegarde de la base dans `sauvegardes/` (les 20 dernières sont gardées).
  Ne pas retirer cette sauvegarde.
- Chez l'hébergeur (bot-hosting.net), ne jamais renvoyer une vieille `guilde.db` par-dessus celle du serveur :
  la base du serveur est la bonne.
