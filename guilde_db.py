"""Tout ce que le bot retient : soldes, raids, enchères.

Les données sont rangées dans un petit fichier (guilde.db) à côté du bot.
Ce fichier ne parle pas à Discord : il fait juste les calculs, comme ça on peut le tester tout seul.
"""
import random
import sqlite3
import time

BANQUE = 0  # numéro spécial : la banque de la guilde (reçoit les restes des partages)

SCHEMA = """
CREATE TABLE IF NOT EXISTS balances(
    guild_id INTEGER, user_id INTEGER, amount INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(guild_id, user_id));
CREATE TABLE IF NOT EXISTS transactions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER,
    delta INTEGER, reason TEXT, at REAL);
CREATE TABLE IF NOT EXISTS raids(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, name TEXT,
    created_at REAL, closed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS raid_members(
    raid_id INTEGER, user_id INTEGER, PRIMARY KEY(raid_id, user_id));
CREATE TABLE IF NOT EXISTS auctions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, raid_id INTEGER, item TEXT,
    min_bid INTEGER, step INTEGER, end_at REAL, status TEXT DEFAULT 'open',
    channel_id INTEGER, message_id INTEGER, winner_id INTEGER, price INTEGER);
CREATE TABLE IF NOT EXISTS bids(
    id INTEGER PRIMARY KEY AUTOINCREMENT, auction_id INTEGER, user_id INTEGER,
    amount INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS settings(
    guild_id INTEGER PRIMARY KEY, server TEXT, albion_guild_id TEXT,
    albion_guild_name TEXT, role_id INTEGER);
CREATE TABLE IF NOT EXISTS links(
    guild_id INTEGER, user_id INTEGER, player_id TEXT, player_name TEXT, linked_at REAL,
    PRIMARY KEY(guild_id, user_id), UNIQUE(guild_id, player_id));
CREATE TABLE IF NOT EXISTS link_history(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER,
    player_id TEXT, player_name TEXT, action TEXT, by_user INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS entries(
    auction_id INTEGER, user_id INTEGER, at REAL, PRIMARY KEY(auction_id, user_id));
CREATE TABLE IF NOT EXISTS role_panels(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER,
    message_id INTEGER, title TEXT, description TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS obj_config(
    guild_id INTEGER PRIMARY KEY, channel_id INTEGER, role_id INTEGER);
CREATE TABLE IF NOT EXISTS objectives(
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER, message_id INTEGER,
    kind TEXT, rarity TEXT, tier TEXT, resource TEXT, zone TEXT, note TEXT, user_id INTEGER,
    created_at REAL, end_at REAL, status TEXT DEFAULT 'open');
CREATE TABLE IF NOT EXISTS role_buttons(
    panel_id INTEGER, role_id INTEGER, label TEXT, emoji TEXT, position INTEGER,
    PRIMARY KEY(panel_id, role_id));
"""

# Colonnes ajoutées après coup : on les AJOUTE seulement si elles manquent (jamais rien d'effacé).
NEW_COLUMNS = {
    "auctions": [("mode", "TEXT DEFAULT 'mises'"), ("loot_total", "INTEGER"),
                 ("repairs", "INTEGER"), ("remise", "TEXT"), ("silverbags", "INTEGER DEFAULT 0")],
    "role_panels": [("image", "TEXT")],
    "role_buttons": [("style", "TEXT DEFAULT 'vert'")],
}

# Remise sur le loot : (nom affiché, pourcentage en dixièmes de %)
REMISES = {"ville": ("Ville", 180), "ho": ("HO", 225)}


def loot_price(total, repairs, remise):
    """(total du loot - réparations) - remise = ce que paie l'acheteur (arrondi vers le bas)."""
    base = total - repairs
    if remise not in REMISES:
        return base
    return base * (1000 - REMISES[remise][1]) // 1000


class GuildDB:
    def __init__(self, path="guilde.db"):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        with self.c:
            for table, cols in NEW_COLUMNS.items():
                have = {r["name"] for r in self.c.execute(f"PRAGMA table_info({table})")}
                for name, decl in cols:
                    if name not in have:
                        self.c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    # ---------------------------------------------------------------- soldes
    def balance(self, g, u):
        row = self.c.execute(
            "SELECT amount FROM balances WHERE guild_id=? AND user_id=?", (g, u)).fetchone()
        return row["amount"] if row else 0

    def _add(self, g, u, delta, reason):
        """Ajoute (ou retire si négatif) des pièces. À appeler dans un bloc 'with self.c'."""
        self.c.execute(
            "INSERT INTO balances(guild_id, user_id, amount) VALUES(?,?,?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET amount = amount + excluded.amount",
            (g, u, delta))
        self.c.execute(
            "INSERT INTO transactions(guild_id, user_id, delta, reason, at) VALUES(?,?,?,?,?)",
            (g, u, delta, reason, time.time()))

    def add(self, g, u, delta, reason):
        with self.c:
            self._add(g, u, delta, reason)
        return self.balance(g, u)

    def set_balance(self, g, u, amount, reason="solde défini"):
        return self.add(g, u, amount - self.balance(g, u), reason)

    def leaderboard(self, g, limit=15):
        return self.c.execute(
            "SELECT user_id, amount FROM balances WHERE guild_id=? AND user_id<>? "
            "ORDER BY amount DESC LIMIT ?", (g, BANQUE, limit)).fetchall()

    def players_total(self, g):
        """Somme des soldes de tous les joueurs (sans la banque) et nombre de joueurs."""
        r = self.c.execute(
            "SELECT COALESCE(SUM(amount),0), COUNT(*) FROM balances WHERE guild_id=? AND user_id<>? "
            "AND amount<>0", (g, BANQUE)).fetchone()
        return r[0], r[1]

    def debts(self, g):
        """Les membres qui doivent de l'argent à la guilde (solde négatif)."""
        return self.c.execute(
            "SELECT user_id, amount FROM balances WHERE guild_id=? AND amount<0 AND user_id<>? "
            "ORDER BY amount ASC", (g, BANQUE)).fetchall()

    def history(self, g, u, limit=10):
        return self.c.execute(
            "SELECT delta, reason, at FROM transactions WHERE guild_id=? AND user_id=? "
            "ORDER BY id DESC LIMIT ?", (g, u, limit)).fetchall()

    # ------------------------------------------------------- réglages Albion
    def get_settings(self, g):
        return self.c.execute("SELECT * FROM settings WHERE guild_id=?", (g,)).fetchone()

    def set_settings(self, g, server, albion_guild_id, albion_guild_name, role_id):
        with self.c:
            self.c.execute(
                "INSERT OR REPLACE INTO settings(guild_id, server, albion_guild_id, "
                "albion_guild_name, role_id) VALUES(?,?,?,?,?)",
                (g, server, albion_guild_id, albion_guild_name, role_id))

    # ------------------------------------------- liens Discord <-> personnage
    def _log_link(self, g, u, pid, name, action, by):
        self.c.execute(
            "INSERT INTO link_history(guild_id, user_id, player_id, player_name, action, by_user, at) "
            "VALUES(?,?,?,?,?,?,?)", (g, u, pid, name, action, by, time.time()))

    def get_link(self, g, u):
        return self.c.execute(
            "SELECT * FROM links WHERE guild_id=? AND user_id=?", (g, u)).fetchone()

    def link_of_player(self, g, pid):
        return self.c.execute(
            "SELECT * FROM links WHERE guild_id=? AND player_id=?", (g, pid)).fetchone()

    def all_links(self, g):
        return self.c.execute(
            "SELECT * FROM links WHERE guild_id=? ORDER BY player_name COLLATE NOCASE",
            (g,)).fetchall()

    def link(self, g, u, pid, name, by):
        """Lie un compte Discord à un personnage. Un compte = un personnage à la fois.
        Renvoie ('pris', autre_user) si le personnage est déjà lié à quelqu'un d'autre,
        ('change', ancien_nom) si le joueur a changé de personnage, ('deja', nom) s'il était
        déjà lié à ce personnage, ou ('ok', None)."""
        other = self.link_of_player(g, pid)
        if other and other["user_id"] != u:
            return "pris", other["user_id"]
        old = self.get_link(g, u)
        if old and old["player_id"] == pid and old["player_name"] == name:
            return "deja", name
        with self.c:
            self.c.execute("DELETE FROM links WHERE guild_id=? AND user_id=?", (g, u))
            self.c.execute(
                "INSERT INTO links(guild_id, user_id, player_id, player_name, linked_at) "
                "VALUES(?,?,?,?,?)", (g, u, pid, name, time.time()))
            if old and old["player_id"] != pid:
                self._log_link(g, u, old["player_id"], old["player_name"], "remplacé", by)
            self._log_link(g, u, pid, name, "lié", by)
        if old and old["player_id"] != pid:
            return "change", old["player_name"]
        return "ok", None

    def delink(self, g, u, by, reason="délié"):
        old = self.get_link(g, u)
        if not old:
            return None
        with self.c:
            self.c.execute("DELETE FROM links WHERE guild_id=? AND user_id=?", (g, u))
            self._log_link(g, u, old["player_id"], old["player_name"], reason, by)
        return old

    def rename_player(self, g, pid, new_name):
        """Albion permet de changer de pseudo : l'identifiant reste le même."""
        with self.c:
            self.c.execute("UPDATE links SET player_name=? WHERE guild_id=? AND player_id=?",
                           (new_name, g, pid))

    def link_history(self, g, u, limit=10):
        return self.c.execute(
            "SELECT * FROM link_history WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT ?",
            (g, u, limit)).fetchall()

    # ------------------------------------------------------------- objectifs
    def obj_config(self, g):
        return self.c.execute("SELECT * FROM obj_config WHERE guild_id=?", (g,)).fetchone()

    def set_obj_config(self, g, channel_id, role_id):
        with self.c:
            self.c.execute("INSERT INTO obj_config(guild_id, channel_id, role_id) VALUES(?,?,?) "
                           "ON CONFLICT(guild_id) DO UPDATE SET channel_id=excluded.channel_id, "
                           "role_id=excluded.role_id", (g, channel_id, role_id))

    def add_objective(self, g, channel_id, kind, rarity, tier, resource, zone, note, user_id, end_at):
        with self.c:
            cur = self.c.execute(
                "INSERT INTO objectives(guild_id, channel_id, kind, rarity, tier, resource, zone, note, "
                "user_id, created_at, end_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (g, channel_id, kind, rarity, tier, resource, zone, note, user_id, time.time(), end_at))
        return cur.lastrowid

    def set_objective_message(self, oid, message_id):
        with self.c:
            self.c.execute("UPDATE objectives SET message_id=? WHERE id=?", (message_id, oid))

    def get_objective(self, oid, g=None):
        row = self.c.execute("SELECT * FROM objectives WHERE id=?", (oid,)).fetchone()
        if row and g is not None and row["guild_id"] != g:
            return None
        return row

    def close_objective(self, oid, status):
        """status = 'done' (pris / fini) ou 'expired' (timer fini). Renvoie True si c'était ouvert."""
        with self.c:
            return self.c.execute("UPDATE objectives SET status=? WHERE id=? AND status='open'",
                                  (status, oid)).rowcount > 0

    def open_objectives(self, g):
        return self.c.execute("SELECT * FROM objectives WHERE guild_id=? AND status='open' "
                              "ORDER BY COALESCE(end_at, 9e18), id", (g,)).fetchall()

    def due_objectives(self, now=None):
        now = now or time.time()
        return [r["id"] for r in self.c.execute(
            "SELECT id FROM objectives WHERE status='open' AND end_at IS NOT NULL AND end_at<=?", (now,))]

    def stale_objectives(self, max_age=6 * 3600, now=None):
        """Objectifs sans timer encore ouverts après 6 h : on les ferme tout seuls."""
        now = now or time.time()
        return [r["id"] for r in self.c.execute(
            "SELECT id FROM objectives WHERE status='open' AND end_at IS NULL AND created_at<=?",
            (now - max_age,))]

    # ---------------------------------------------------------- rôles-réaction
    def create_panel(self, g, channel_id, title, description):
        with self.c:
            cur = self.c.execute(
                "INSERT INTO role_panels(guild_id, channel_id, title, description, created_at) "
                "VALUES(?,?,?,?,?)", (g, channel_id, title, description, time.time()))
        return cur.lastrowid

    def set_panel_message(self, pid, channel_id, message_id):
        with self.c:
            self.c.execute("UPDATE role_panels SET channel_id=?, message_id=? WHERE id=?",
                           (channel_id, message_id, pid))

    def update_panel_text(self, pid, title=None, description=None, image=None):
        with self.c:
            if image is not None:
                self.c.execute("UPDATE role_panels SET image=? WHERE id=?", (image or None, pid))
            if title is not None:
                self.c.execute("UPDATE role_panels SET title=? WHERE id=?", (title, pid))
            if description is not None:
                self.c.execute("UPDATE role_panels SET description=? WHERE id=?", (description, pid))

    def get_panel(self, pid, g=None):
        row = self.c.execute("SELECT * FROM role_panels WHERE id=?", (pid,)).fetchone()
        if row and g is not None and row["guild_id"] != g:
            return None
        return row

    def panels(self, g):
        return self.c.execute("SELECT * FROM role_panels WHERE guild_id=? ORDER BY id", (g,)).fetchall()

    def panel_buttons(self, pid):
        return self.c.execute(
            "SELECT * FROM role_buttons WHERE panel_id=? ORDER BY position, rowid", (pid,)).fetchall()

    def panel_has_role(self, pid, role_id):
        return self.c.execute("SELECT 1 FROM role_buttons WHERE panel_id=? AND role_id=?",
                              (pid, role_id)).fetchone() is not None

    def set_panel_button(self, pid, role_id, label, emoji, style="vert"):
        """Ajoute le bouton, ou le met à jour s'il existe déjà. Renvoie 'ajoute' ou 'modifie'."""
        with self.c:
            if self.panel_has_role(pid, role_id):
                self.c.execute("UPDATE role_buttons SET label=?, emoji=?, style=? WHERE panel_id=? AND role_id=?",
                               (label, emoji, style, pid, role_id))
                return "modifie"
            pos = self.c.execute("SELECT COALESCE(MAX(position),0)+1 FROM role_buttons WHERE panel_id=?",
                                 (pid,)).fetchone()[0]
            self.c.execute("INSERT INTO role_buttons(panel_id, role_id, label, emoji, position, style) "
                           "VALUES(?,?,?,?,?,?)", (pid, role_id, label, emoji, pos, style))
            return "ajoute"

    def remove_panel_button(self, pid, role_id):
        with self.c:
            return self.c.execute("DELETE FROM role_buttons WHERE panel_id=? AND role_id=?",
                                  (pid, role_id)).rowcount > 0

    def delete_panel(self, pid):
        """Efface seulement la configuration du panneau (aucune donnée de joueur)."""
        with self.c:
            self.c.execute("DELETE FROM role_buttons WHERE panel_id=?", (pid,))
            self.c.execute("DELETE FROM role_panels WHERE id=?", (pid,))

    def remove_player(self, g, u):
        """Efface un joueur du bot : lien, solde, historique, raids et mises en cours.
        Les enchères déjà terminées gardent leur gagnant (c'est l'historique de la guilde)."""
        link = self.get_link(g, u)
        bal = self.balance(g, u)
        open_ids = [a["id"] for a in self.open_auctions(g)]
        with self.c:
            raids = self.c.execute(
                "DELETE FROM raid_members WHERE user_id=? "
                "AND raid_id IN (SELECT id FROM raids WHERE guild_id=?)", (u, g)).rowcount
            bids_auctions = [r[0] for r in self.c.execute(
                f"SELECT DISTINCT auction_id FROM bids WHERE user_id=? AND auction_id IN "
                f"({','.join('?' * len(open_ids)) or 'NULL'})", (u, *open_ids))]
            self.c.execute(
                f"DELETE FROM bids WHERE user_id=? AND auction_id IN "
                f"({','.join('?' * len(open_ids)) or 'NULL'})", (u, *open_ids))
            for (aid,) in self.c.execute(
                    f"SELECT auction_id FROM entries WHERE user_id=? AND auction_id IN "
                    f"({','.join('?' * len(open_ids)) or 'NULL'})", (u, *open_ids)).fetchall():
                if aid not in bids_auctions:
                    bids_auctions.append(aid)
            self.c.execute(
                f"DELETE FROM entries WHERE user_id=? AND auction_id IN "
                f"({','.join('?' * len(open_ids)) or 'NULL'})", (u, *open_ids))
            self.c.execute("DELETE FROM links WHERE guild_id=? AND user_id=?", (g, u))
            self.c.execute("DELETE FROM link_history WHERE guild_id=? AND user_id=?", (g, u))
            self.c.execute("DELETE FROM balances WHERE guild_id=? AND user_id=?", (g, u))
            self.c.execute("DELETE FROM transactions WHERE guild_id=? AND user_id=?", (g, u))
        return {"character": link["player_name"] if link else None, "balance": bal,
                "raids": raids, "auctions": bids_auctions}

    def transfer_account(self, g, old, new, by):
        """Un joueur a changé de compte Discord : on déplace solde, raids, mises et lien."""
        moved = self.balance(g, old)
        old_link = self.get_link(g, old)
        new_link = self.get_link(g, new)
        with self.c:
            if moved:
                self._add(g, old, -moved, f"transféré vers le compte {new}")
                self._add(g, new, moved, f"transféré depuis le compte {old}")
            self.c.execute(
                "INSERT OR IGNORE INTO raid_members(raid_id, user_id) "
                "SELECT raid_id, ? FROM raid_members WHERE user_id=? "
                "AND raid_id IN (SELECT id FROM raids WHERE guild_id=?)", (new, old, g))
            raids = self.c.execute(
                "DELETE FROM raid_members WHERE user_id=? "
                "AND raid_id IN (SELECT id FROM raids WHERE guild_id=?)", (old, g)).rowcount
            self.c.execute(
                "UPDATE bids SET user_id=? WHERE user_id=? AND auction_id IN "
                "(SELECT id FROM auctions WHERE guild_id=? AND status='open')", (new, old, g))
            self.c.execute(
                "INSERT OR IGNORE INTO entries(auction_id, user_id, at) "
                "SELECT auction_id, ?, at FROM entries WHERE user_id=? AND auction_id IN "
                "(SELECT id FROM auctions WHERE guild_id=? AND status='open')", (new, old, g))
            self.c.execute(
                "DELETE FROM entries WHERE user_id=? AND auction_id IN "
                "(SELECT id FROM auctions WHERE guild_id=? AND status='open')", (old, g))
            if old_link:
                self.c.execute("DELETE FROM links WHERE guild_id=? AND user_id=?", (g, old))
                self._log_link(g, old, old_link["player_id"], old_link["player_name"],
                               f"transféré vers {new}", by)
                if not new_link:
                    self.c.execute(
                        "INSERT INTO links(guild_id, user_id, player_id, player_name, linked_at) "
                        "VALUES(?,?,?,?,?)",
                        (g, new, old_link["player_id"], old_link["player_name"], time.time()))
                    self._log_link(g, new, old_link["player_id"], old_link["player_name"],
                                   f"transféré depuis {old}", by)
        return {"balance": moved, "raids": raids,
                "character": old_link["player_name"] if old_link and not new_link else None}

    # ----------------------------------------------------------------- raids
    def create_raid(self, g, name):
        with self.c:
            cur = self.c.execute(
                "INSERT INTO raids(guild_id, name, created_at) VALUES(?,?,?)", (g, name, time.time()))
        return cur.lastrowid

    def get_raid(self, g, rid):
        return self.c.execute(
            "SELECT * FROM raids WHERE guild_id=? AND id=?", (g, rid)).fetchone()

    def list_raids(self, g, limit=10):
        return self.c.execute(
            "SELECT r.*, (SELECT COUNT(*) FROM raid_members m WHERE m.raid_id=r.id) AS n "
            "FROM raids r WHERE guild_id=? ORDER BY id DESC LIMIT ?", (g, limit)).fetchall()

    def add_members(self, rid, user_ids):
        before = len(self.members(rid))
        with self.c:
            self.c.executemany(
                "INSERT OR IGNORE INTO raid_members(raid_id, user_id) VALUES(?,?)",
                [(rid, u) for u in user_ids])
        return len(self.members(rid)) - before

    def remove_member(self, rid, u):
        with self.c:
            cur = self.c.execute(
                "DELETE FROM raid_members WHERE raid_id=? AND user_id=?", (rid, u))
        return cur.rowcount > 0

    def members(self, rid):
        return [r["user_id"] for r in self.c.execute(
            "SELECT user_id FROM raid_members WHERE raid_id=? ORDER BY user_id", (rid,))]

    def delete_raid(self, g, rid):
        """Supprime un raid et sa liste de participants.
        Refusé s'il a une enchère en cours. L'argent déjà partagé ne bouge pas."""
        if not self.get_raid(g, rid):
            return "absent"
        if self.c.execute("SELECT 1 FROM auctions WHERE raid_id=? AND status='open'",
                          (rid,)).fetchone():
            return "enchere_ouverte"
        with self.c:
            self.c.execute("DELETE FROM raid_members WHERE raid_id=?", (rid,))
            self.c.execute("DELETE FROM raids WHERE id=? AND guild_id=?", (rid, g))
        return "ok"

    def close_raid(self, rid):
        with self.c:
            self.c.execute("UPDATE raids SET closed=1 WHERE id=?", (rid,))

    # -------------------------------------------------------------- enchères
    def create_auction(self, g, rid, item, min_bid, step, duration_s, mode="mises",
                       loot_total=None, repairs=None, remise=None):
        """mode 'mises' : enchère classique (min_bid = mise de départ).
        mode 'tirage' : prix fixe (min_bid), un gagnant tiré au sort parmi les inscrits."""
        with self.c:
            cur = self.c.execute(
                "INSERT INTO auctions(guild_id, raid_id, item, min_bid, step, end_at, mode, "
                "loot_total, repairs, remise) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (g, rid, item, min_bid, step, time.time() + duration_s, mode,
                 loot_total, repairs, remise))
        return cur.lastrowid

    def add_to_total(self, g, aid, amount):
        """Ajoute un montant au total du loot d'un lootsplit en cours et recalcule le prix
        (réparations et remise comprises). Renvoie (statut, enchère)."""
        a = self.get_auction(aid, g)
        if not a or a["status"] != "open":
            return "absente", a
        if a["loot_total"] is None:
            return "sans_total", a
        if a["mode"] != "tirage" and self.top_bid(aid):
            return "deja_mise", a
        total = a["loot_total"] + amount
        price = loot_price(total, a["repairs"] or 0, a["remise"])
        if price < 1:
            return "trop_petit", a
        with self.c:
            self.c.execute("UPDATE auctions SET loot_total=?, min_bid=? WHERE id=?",
                           (total, price, aid))
        return "ok", self.get_auction(aid)

    def entries(self, aid):
        return [r[0] for r in self.c.execute(
            "SELECT user_id FROM entries WHERE auction_id=? ORDER BY at", (aid,))]

    def toggle_entry(self, g, aid, u, now=None):
        """Inscrit (ou désinscrit s'il l'était déjà) un joueur au tirage. Renvoie (ok, message)."""
        now = now or time.time()
        a = self.get_auction(aid, g)
        if not a or a["mode"] != "tirage":
            return False, f"Le tirage #{aid} n'existe pas."
        if a["status"] != "open" or now >= a["end_at"]:
            return False, f"Le tirage #{aid} est terminé."
        with self.c:
            if self.c.execute("DELETE FROM entries WHERE auction_id=? AND user_id=?",
                              (aid, u)).rowcount:
                return True, f"Tu es désinscrit du tirage **{a['item']}**."
            self.c.execute("INSERT INTO entries(auction_id, user_id, at) VALUES(?,?,?)",
                           (aid, u, now))
        prix = f"{a['min_bid']:,}".replace(",", " ")
        return True, (f"🎟️ Tu es inscrit au tirage **{a['item']}** (prix fixe {prix}). "
                      f"Reclique pour te désinscrire.")

    def set_message(self, aid, channel_id, message_id):
        with self.c:
            self.c.execute("UPDATE auctions SET channel_id=?, message_id=? WHERE id=?",
                           (channel_id, message_id, aid))

    def get_auction(self, aid, g=None):
        if g is None:
            return self.c.execute("SELECT * FROM auctions WHERE id=?", (aid,)).fetchone()
        return self.c.execute(
            "SELECT * FROM auctions WHERE id=? AND guild_id=?", (aid, g)).fetchone()

    def open_auctions(self, g):
        return self.c.execute(
            "SELECT * FROM auctions WHERE guild_id=? AND status='open' ORDER BY end_at",
            (g,)).fetchall()

    def top_bid(self, aid):
        return self.c.execute(
            "SELECT user_id, amount FROM bids WHERE auction_id=? ORDER BY amount DESC, id ASC LIMIT 1",
            (aid,)).fetchone()

    def next_min(self, a):
        top = self.top_bid(a["id"])
        return top["amount"] + a["step"] if top else a["min_bid"]

    def reserved(self, g, u, exclude_aid=None):
        """Pièces 'bloquées' : ce que le membre a promis là où il est en tête."""
        total = 0
        for a in self.open_auctions(g):
            if a["id"] == exclude_aid:
                continue
            top = self.top_bid(a["id"])
            if top and top["user_id"] == u:
                total += top["amount"]
        return total

    def available(self, g, u, exclude_aid=None):
        return self.balance(g, u) - self.reserved(g, u, exclude_aid)

    def place_bid(self, g, aid, u, amount, now=None, anti_snipe=30):
        """Renvoie (ok, message). Prolonge l'enchère si quelqu'un mise dans les dernières secondes."""
        now = now or time.time()
        a = self.get_auction(aid, g)
        if not a:
            return False, f"L'enchère #{aid} n'existe pas."
        if a["mode"] == "tirage":
            return False, f"#{aid} est un tirage au sort : clique sur « Je participe » sous le message."
        if a["status"] != "open" or now >= a["end_at"]:
            return False, f"L'enchère #{aid} est terminée."
        need = self.next_min(a)
        if amount < need:
            return False, f"Il faut miser au moins **{need}**."
        # Pas besoin d'avoir le solde : le gagnant paie avec son argent en jeu.
        # S'il a déjà un solde positif (des parts de raid), il est utilisé en premier.
        with self.c:
            self.c.execute("INSERT INTO bids(auction_id, user_id, amount, at) VALUES(?,?,?,?)",
                           (aid, u, amount, now))
            if a["end_at"] - now < anti_snipe:
                self.c.execute("UPDATE auctions SET end_at=? WHERE id=?", (now + anti_snipe, aid))
        return True, f"Enchère de **{amount}** acceptée sur **{a['item']}** !"

    def due_auctions(self, now=None):
        now = now or time.time()
        return [r["id"] for r in self.c.execute(
            "SELECT id FROM auctions WHERE status='open' AND end_at<=?", (now,))]

    def add_silverbags(self, g, aid, amount):
        """Ajoute des silverbags au partage d'une enchère en cours (pas dans le prix du tab)."""
        a = self.get_auction(aid, g)
        if not a or a["status"] != "open":
            return "absente", a
        with self.c:
            self.c.execute("UPDATE auctions SET silverbags=COALESCE(silverbags,0)+? WHERE id=?", (amount, aid))
        return "ok", self.get_auction(aid)

    def finish(self, aid):
        """Termine l'enchère. Le gagnant paie en jeu (sa balance ne bouge pas) ;
        le prix est partagé entre les membres du raid (crédité sur leur balance)."""
        a = self.get_auction(aid)
        if not a or a["status"] != "open":
            return None
        g = a["guild_id"]
        if a["mode"] == "tirage":
            ents = self.entries(aid)
            winner = random.SystemRandom().choice(ents) if ents else None
            price = a["min_bid"]
        else:
            top = self.top_bid(aid)
            ents = []
            winner, price = (top["user_id"], top["amount"]) if top else (None, 0)
        bags = a["silverbags"] or 0
        members = self.members(a["raid_id"])
        # les silverbags sont partagés même si le tab n'est pas vendu
        payout = (price if winner is not None else 0) + bags
        share = payout // len(members) if members else 0
        rest = payout - share * len(members)
        label = f"enchère #{aid} : {a['item']}"
        with self.c:
            if payout:
                for m in members:
                    self._add(g, m, share, f"part {label}")
                if rest:
                    self._add(g, BANQUE, rest, f"reste {label}")
            if winner is None:
                self.c.execute("UPDATE auctions SET status='unsold' WHERE id=?", (aid,))
            else:
                self.c.execute("UPDATE auctions SET status='done', winner_id=?, price=? WHERE id=?",
                               (winner, price, aid))
        res = {"item": a["item"], "mode": a["mode"], "bags": bags, "payout": payout,
               "members": members, "share": share, "rest": rest}
        if winner is None:
            return {"status": "unsold", **res}
        return {"status": "done", "winner": winner, "price": price, "entrants": len(ents), **res}

    def reset_auctions(self, g):
        """Efface toutes les enchères terminées du serveur et repart au numéro 1.
        Refusé s'il reste une enchère en cours. Les soldes ne bougent pas."""
        if self.open_auctions(g):
            return "enchere_ouverte", 0
        n = self.c.execute("SELECT COUNT(*) FROM auctions WHERE guild_id=?", (g,)).fetchone()[0]
        with self.c:
            self.c.execute("DELETE FROM bids WHERE auction_id IN "
                           "(SELECT id FROM auctions WHERE guild_id=?)", (g,))
            self.c.execute("DELETE FROM entries WHERE auction_id IN "
                           "(SELECT id FROM auctions WHERE guild_id=?)", (g,))
            self.c.execute("DELETE FROM auctions WHERE guild_id=?", (g,))
            # le compteur ne repart à 1 que si plus aucune enchère n'existe (tous serveurs)
            if not self.c.execute("SELECT 1 FROM auctions LIMIT 1").fetchone():
                self.c.execute("DELETE FROM sqlite_sequence WHERE name IN ('auctions','bids')")
        return "ok", n

    def cancel(self, aid):
        with self.c:
            cur = self.c.execute(
                "UPDATE auctions SET status='cancelled' WHERE id=? AND status='open'", (aid,))
        return cur.rowcount > 0
