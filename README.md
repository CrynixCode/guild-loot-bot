# Bot de guilde : soldes, enchères de loot, partage des gains

## Comment ça marche

1. Un officier crée un **raid** et y ajoute les participants.
2. Il met un **loot aux enchères** pour ce raid.
3. Tout le monde peut miser, **même avec 0 dans le bot** (boutons sous l'enchère, ou `/encherir`).
4. À la fin, le prix est **partagé à parts égales** entre tous les participants du raid.
   S'il reste quelques pièces (division pas ronde), elles vont à la **banque de guilde**.
5. Le gagnant **paie en jeu** directement à un officier. Les enchères ne touchent **pas** à sa balance :
   il n'y a pas de dettes dans le bot.

La balance dans le bot = ce que la guilde doit au membre (ses parts de raid).
Quand un officier la lui verse en jeu : `/gestion payer @membre`.

Sécurités incluses :
- Une mise dans les 30 dernières secondes **prolonge** l'enchère de 30 s (pas de « snipe »).
- Quand quelqu'un est dépassé, le bot le mentionne.
- Les boutons continuent de marcher après un redémarrage du bot.

## Les commandes

**Pour tout le monde**

| commande | ce qu'elle fait |
|---|---|
| `/bal [membre]` | voir une balance (un solde) |
| `/classement` | les plus riches + le total de silver de tous les joueurs + la banque de guilde |
| `/historique [membre]` | les derniers gains et dépenses |
| `/encheres` | les enchères en cours |
| `/encherir <n°> <montant>` | miser (on peut aussi cliquer sur les boutons) |
| `/link <pseudo>` | lier ton compte Discord à ton personnage Albion (il doit être dans la guilde) |
| `/delink` | retirer ton lien |
| `/profil [membre]` | personnage lié, solde, anciens personnages |

**Pour les officiers** (permission « Gérer le serveur », modifiable dans Paramètres du serveur > Intégrations)

| commande | ce qu'elle fait |
|---|---|
| `/gestion payer @membre [montant]` | la guilde a versé en jeu ce qu'elle devait au membre |
| `/gestion ajouter @membre <montant> [raison]` | donner des pièces |
| `/gestion retirer @membre <montant> [raison]` | retirer des pièces |
| `/gestion definir @membre <montant>` | fixer un solde |
| `/raid creer <nom>` | créer un raid (donne son numéro) |
| `/raid vocal <n°>` | ajouter **tout ton salon vocal** au raid |
| `/raid killboard <n°> <lien>` | ajouter **les joueurs de ta guilde présents sur un killboard** (lien albionbb, un ou plusieurs combats). Seuls les joueurs liés avec `/link` sont ajoutés, et le bot **les tague** dans un message ; il liste les autres |
| `/raid ajouter <n°> @a @b @c` | ajouter des participants à la main |
| `/raid retirer <n°> @membre` | enlever quelqu'un |
| `/raid voir <n°>` / `/raid liste` | voir les participants / les raids |
| `/raid supprimer <n°> True` | supprimer un raid (les soldes ne changent pas) |
| `/enchere lancer <raid> <nom> [prix_min] [duree_minutes] [pas]` | lancer une enchère (défaut : 10, 5 min, pas de 5) |
| `/enchere lancer ... mode:Prix fixe + tirage au sort` | **tirage au sort** : les joueurs cliquent « Je participe », un gagnant est tiré au sort à la fin et paie le prix fixe |
| `/enchere lancer ... total_loot:<valeur> [reparations] [remise]` | le prix est **calculé tout seul** : (total loot − réparations) − 18 % (Ville) ou − 22,5 % (HO). C'est la mise de départ (mises) ou le prix fixe (tirage) |
| `/enchere ajouter <n°> <montant>` | **ajouter un montant au total du loot** d'un lootsplit en cours : le prix est recalculé (réparations et remise comprises) et le message mis à jour |
| `/enchere silverbag <n°> <montant>` | ajoute des **silverbags au payout** : ils ne changent **pas** le prix du tab, mais sont partagés entre les joueurs du raid à la fin (même si personne n'achète) |
| `/enchere finir <n°>` | terminer tout de suite |
| `/enchere annuler <n°>` | annuler (personne ne paie) |
| `/enchere reset True` | effacer l’historique des enchères, la prochaine repart au n°1 (soldes inchangés) |
| `/joueur config <serveur> <guilde> [rôle]` | régler la guilde Albion (une seule fois) ; le rôle est donné aux membres liés |
| `/joueur supprimer @membre True` | efface le joueur du bot : lien, solde, historique, raids et mises en cours (marche aussi avec son ID s'il a quitté le Discord) |
| `/joueur link @membre <pseudo>` / `/joueur delink @membre` | lier / délier quelqu'un à sa place |
| `/joueur transferer @ancien @nouveau` | un joueur change de compte Discord : déplace solde, raids, mises et personnage |
| `/joueur liste` | tous les membres liés |
| `/roles creer #salon [titre] [texte] [image]` | poste un **panneau de rôles** permanent (titre, encadré avec le logo du serveur, boutons) |
| `/roles ajouter <n°> @rôle [texte] [emoji] [couleur]` | ajoute (ou modifie) un bouton : un clic donne le rôle, un 2e clic le retire. Couleur : vert, rouge, bleu, gris |
| `/roles retirer <n°> @rôle` / `/roles modifier <n°> [titre] [texte] [image]` | enlever un bouton / changer le texte ou l'image |
| `/roles reposter <n°> [#salon]` / `/roles liste` / `/roles supprimer <n°> True` | reposter (ou déplacer) le panneau / voir les panneaux / le supprimer (les membres gardent leurs rôles) |
| `/salon-objectifs #salon [@rôle]` | (officiers) choisir le salon où sont postés les objectifs, et un rôle à mentionner |
| `/objectif vortex <rareté> <zone> [timer] [note]` / `/objectif orbe ...` | signaler un vortex ou un orbe de puissance (Peu Commun, Rare, Épique, Légendaire) |
| `/objectif node <tier> <ressource> <zone> [timer] [note]` | signaler un node 4.4 à 8.4 ; la ressource est obligatoire (bois, minerai, pierre, fibre, peau) |
| `/objectif liste` | les objectifs en cours. Le timer (`25`, `1h20`, `12:30`...) affiche un compte à rebours ; à la fin le message passe en « Timer fini ». Bouton « Pris / terminé » pour celui qui l'a signalé ou un officier |

## Liens Discord ↔ Albion

- Un compte Discord = **un** personnage à la fois. Un personnage ne peut pas être lié à deux comptes.
- **Changement de personnage** : le joueur refait `/link <nouveau pseudo>`. Le solde reste (il est sur le compte
  Discord, pas sur le personnage) et l'ancien personnage apparaît dans `/profil`.
- **Changement de pseudo dans Albion** : le joueur refait `/link <nouveau pseudo>` (c'est le même personnage pour le bot).
- **Changement de compte Discord** : un officier fait `/joueur transferer @ancien @nouveau`.
- **Joueur parti** : un officier fait `/joueur supprimer @membre True`. Son solde ou sa dette est effacé : règle-le avant.
  Le bot ne kicke jamais personne.
- `/link` vérifie le personnage avec l'API publique d'Albion. Elle peut avoir quelques heures de retard, et elle tombe
  parfois en panne : dans ce cas le bot le dit et ne touche à rien.

## Installation (10 minutes)

1. **Créer le bot** : va sur https://discord.com/developers/applications > *New Application* > donne un nom.
2. Onglet **Bot** > *Reset Token* > copie le token.
3. Dans ce dossier, copie `.env.example` en `.env` et colle le token après `DISCORD_TOKEN=`.
   (Ne partage jamais ce token : c'est le mot de passe du bot.)
4. Optionnel mais pratique : dans Discord, active le *Mode développeur* (Paramètres > Avancés),
   clic droit sur ton serveur > *Copier l'identifiant*, et colle-le après `GUILD_ID=`.
   Les commandes apparaissent alors tout de suite (sinon ça peut prendre jusqu'à 1 h).
5. **Inviter le bot** : onglet **OAuth2 > URL Generator**, coche `bot` et `applications.commands`,
   puis les permissions *Send Messages*, *Embed Links*, *Read Message History*, *View Channels*,
   et si tu utilises un rôle membre : *Manage Roles*.
   Ouvre le lien généré et choisis ton serveur.
   Dans Paramètres du serveur > Rôles, place le rôle du bot **au-dessus** du rôle membre.
6. **Lancer** : double-clique sur `lancer.bat` (ou `python bot.py`).
   Quand tu vois « Le bot est prêt ! », c'est bon. Le bot ne marche que tant que cette fenêtre est ouverte.

Les données sont dans `guilde.db` (créé au premier lancement). Garde-le : c'est la mémoire des soldes.

## Héberger sur bot-hosting.net

1. Crée un serveur **Python** sur bot-hosting.net.
2. Mets le code dessus : soit en important ce dépôt GitHub (si le panel le propose), soit en envoyant les fichiers
   avec le gestionnaire de fichiers du panel.
3. Avec le gestionnaire de fichiers, crée un fichier **`.env`** (copie de `.env.example`) et colle ton token dedans.
4. Pour garder les soldes actuels, envoie aussi ton fichier **`guilde.db`** dans le même dossier que `bot.py`.
5. Fichier de démarrage : `bot.py` (ou `main.py`, qui fait la même chose). Les paquets de `requirements.txt` s'installent
   au démarrage.
6. Éteins le bot sur ton PC **avant** de le démarrer sur l'hébergeur : sinon les deux auraient chacun leurs propres soldes.

Pense à télécharger `guilde.db` depuis le panel de temps en temps : c'est ta sauvegarde.
