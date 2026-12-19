"""Bot Discord de guilde : soldes, raids, enchères sur le loot et partage des gains.

Lancer :  python bot.py      (le token se met dans le fichier .env, voir LISEZMOI.md)
"""
import asyncio
import os
import re
import time

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

import albion
from guilde_db import BANQUE, REMISES, GuildDB, loot_price

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = os.getenv("GUILD_ID", "").strip()
MONNAIE = os.getenv("MONNAIE", "silver")

HERE = os.path.dirname(os.path.abspath(__file__))
SILVER_PNG = os.path.join(HERE, "assets", "silver.png")
DB_FILE = os.path.join(HERE, "guilde.db")


def backup_db(keep=20):
    """Copie de sécurité de la base à chaque démarrage (soldes, liens...). Garde les 20 dernières."""
    import sqlite3
    import time
    if not os.path.exists(DB_FILE):
        return
    folder = os.path.join(HERE, "sauvegardes")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, time.strftime("guilde-%Y%m%d-%H%M%S.db"))
    src, dst = sqlite3.connect(DB_FILE), sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    old = sorted(f for f in os.listdir(folder) if f.startswith("guilde-") and f.endswith(".db"))
    for f in old[:-keep]:
        os.remove(os.path.join(folder, f))
    print(f"Sauvegarde de la base : sauvegardes/{os.path.basename(dest)}")


try:
    backup_db()
except Exception as e:  # une sauvegarde ratée ne doit jamais empêcher le bot de démarrer
    print("Sauvegarde impossible :", repr(e))
db = GuildDB(DB_FILE)
lock = asyncio.Lock()  # une seule enchère traitée à la fois -> pas de bug de double mise

intents = discord.Intents.default()  # inclut les salons vocaux (pour /raid vocal)
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
ADMIN = discord.Permissions(manage_guild=True)  # "Gérer le serveur" = officiers


def m(n):
    return f"**{n:,}** {MONNAIE}".replace(",", " ")


def who(u):
    return "la banque de guilde" if u == BANQUE else f"<@{u}>"


# ============================================================ affichage enchère
def auction_embed(a):
    top = db.top_bid(a["id"])
    raid = db.get_raid(a["guild_id"], a["raid_id"])
    members = db.members(a["raid_id"])
    colors = {"open": 0xF1C40F, "done": 0x2ECC71, "unsold": 0x95A5A6, "cancelled": 0xE74C3C}
    tirage = a["mode"] == "tirage"
    title = f"🎲 Tirage #{a['id']} : {a['item']}" if tirage else f"🪙 Enchère #{a['id']} : {a['item']}"
    e = discord.Embed(title=title, color=colors[a["status"]])
    e.add_field(name="Raid", value=f"#{raid['id']} {raid['name']} ({len(members)} participants)"
                if raid else "raid supprimé")
    if a["loot_total"] is not None:
        calc = f"{m(a['loot_total'])} − {m(a['repairs'] or 0)} de réparations"
        if a["remise"] in REMISES:
            name, pct = REMISES[a["remise"]]
            calc = f"({calc}) − {pct / 10:g} % ({name})".replace(".", ",")
        e.add_field(name="Calcul du prix", value=f"{calc} = {m(a['min_bid'])}", inline=False)
    bags = a["silverbags"] or 0
    if bags:
        e.add_field(name="💰 Silverbags", inline=False,
                    value=f"{m(bags)} : pas dans le prix du tab, partagés entre les joueurs du raid")
    if tirage and a["status"] == "open":
        ents = db.entries(a["id"])
        e.add_field(name="Prix fixe", value=m(a["min_bid"]))
        e.add_field(name="Inscrits", value=str(len(ents)))
        e.add_field(name="Tirage", value=f"<t:{int(a['end_at'])}:R>", inline=False)
        if ents:
            e.add_field(name="Participants", inline=False,
                        value=" ".join(f"<@{u}>" for u in ents)[:1000])
        e.set_footer(text="Clique sur « Je participe » pour t'inscrire (reclique pour te désinscrire). "
                          "Un gagnant est tiré au sort à la fin et paie le prix fixe.")
    elif a["status"] == "open":
        e.add_field(name="Meilleure offre",
                    value=f"{m(top['amount'])} par <@{top['user_id']}>" if top else "aucune")
        e.add_field(name="Mise minimum", value=m(db.next_min(a)))
        e.add_field(name="Fin", value=f"<t:{int(a['end_at'])}:R>", inline=False)
        e.set_footer(text="Clique sur un bouton ou tape /encherir. Une mise dans les 30 dernières "
                          "secondes prolonge de 30 s.")
    elif a["status"] == "done":
        e.add_field(name="Gagnant" + (" (tiré au sort)" if tirage else ""),
                    value=f"<@{a['winner_id']}> pour {m(a['price'])}")
        share = (a["price"] + bags) // len(members) if members else 0
        e.add_field(name="Partage", value=f"{m(share)} par participant")
    elif a["status"] == "unsold":
        e.description = "Personne ne s'est inscrit." if tirage else "Personne n'a misé."
        if bags and members:
            e.add_field(name="Partage", value=f"{m(bags // len(members))} par participant (silverbags)")
    else:
        e.description = "Enchère annulée."
    return e


class BidButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"bid:(?P<aid>\d+):(?P<kind>min|custom|join)"):
    """Boutons sous l'enchère. Ils marchent même après un redémarrage du bot."""

    def __init__(self, aid: int, kind: str):
        if kind == "join":
            btn = discord.ui.Button(label="Je participe", emoji="🎟️",
                                    style=discord.ButtonStyle.success, custom_id=f"bid:{aid}:join")
        elif kind == "min":
            btn = discord.ui.Button(label="Miser le minimum", emoji="⬆️",
                                    style=discord.ButtonStyle.success, custom_id=f"bid:{aid}:min")
        else:
            btn = discord.ui.Button(label="Choisir ma mise", emoji="✏️",
                                    style=discord.ButtonStyle.primary, custom_id=f"bid:{aid}:custom")
        super().__init__(btn)
        self.aid, self.kind = aid, kind

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["aid"]), match["kind"])

    async def callback(self, interaction: discord.Interaction):
        if self.kind == "join":
            async with lock:
                ok, msg = db.toggle_entry(interaction.guild_id, self.aid, interaction.user.id)
            await interaction.response.send_message(msg, ephemeral=True)
            if ok:
                await refresh_message(db.get_auction(self.aid))
            return
        if self.kind == "custom":
            await interaction.response.send_modal(BidModal(self.aid))
            return
        a = db.get_auction(self.aid)
        if not a:
            await interaction.response.send_message("Enchère introuvable.", ephemeral=True)
            return
        await do_bid(interaction, self.aid, db.next_min(a))


def auction_view(aid, mode="mises"):
    v = discord.ui.View(timeout=None)
    if mode == "tirage":
        v.add_item(BidButton(aid, "join"))
    else:
        v.add_item(BidButton(aid, "min"))
        v.add_item(BidButton(aid, "custom"))
    return v


class BidModal(discord.ui.Modal, title="Enchérir"):
    montant = discord.ui.TextInput(label="Ta mise", placeholder="ex : 150", max_length=12)

    def __init__(self, aid):
        super().__init__()
        self.aid = aid

    async def on_submit(self, interaction: discord.Interaction):
        txt = self.montant.value.replace(" ", "")
        if not txt.isdigit():
            await interaction.response.send_message("Écris juste un nombre 🙂", ephemeral=True)
            return
        await do_bid(interaction, self.aid, int(txt))


async def refresh_message(a):
    """Met à jour le message de l'enchère dans le salon."""
    if not a["channel_id"]:
        return
    try:
        ch = client.get_channel(a["channel_id"]) or await client.fetch_channel(a["channel_id"])
        view = auction_view(a["id"], a["mode"]) if a["status"] == "open" else None
        await ch.get_partial_message(a["message_id"]).edit(embed=auction_embed(a), view=view)
    except discord.HTTPException:
        pass


async def do_bid(interaction: discord.Interaction, aid: int, amount: int):
    async with lock:
        before = db.top_bid(aid)
        ok, msg = db.place_bid(interaction.guild_id, aid, interaction.user.id, amount)
    await interaction.response.send_message(msg, ephemeral=True)
    if ok:
        a = db.get_auction(aid)
        await refresh_message(a)
        if before and before["user_id"] != interaction.user.id and a["channel_id"]:
            ch = client.get_channel(a["channel_id"])
            if ch:
                await ch.send(f"<@{before['user_id']}> tu as été dépassé sur **{a['item']}** "
                              f"({m(amount)} par {interaction.user.mention}).",
                              allowed_mentions=discord.AllowedMentions(users=True))


async def close_auction(aid):
    async with lock:
        res = db.finish(aid)
    if not res:
        return None
    a = db.get_auction(aid)
    await refresh_message(a)
    ch = client.get_channel(a["channel_id"]) if a["channel_id"] else None
    if ch:
        if res["status"] == "unsold":
            if res["mode"] == "tirage":
                txt = f"⌛ Tirage #{aid} **{res['item']}** : personne ne s'est inscrit."
            else:
                txt = f"⌛ Enchère #{aid} **{res['item']}** : personne n'a misé."
            if res["payout"]:
                txt += (f"\n💰 Les silverbags ({m(res['bags'])}) sont quand même partagés : "
                        f"{len(res['members'])} participants reçoivent chacun {m(res['share'])}.")
                if res["rest"]:
                    txt += f" (reste de {m(res['rest'])} pour la banque de guilde)"
            await ch.send(txt)
        else:
            txt = ""
            if res["mode"] == "tirage":
                txt = f"🎲 Tirage au sort parmi **{res['entrants']}** inscrit(s)...\n"
            txt += f"🎉 <@{res['winner']}> remporte **{res['item']}** pour {m(res['price'])} !\n"
            if res["bags"]:
                txt += (f"💰 Payout : {m(res['price'])} + {m(res['bags'])} de silverbags = "
                        f"{m(res['payout'])}.\n")
            txt += f"💰 {len(res['members'])} participants reçoivent chacun {m(res['share'])}."
            if res["rest"]:
                txt += f" (reste de {m(res['rest'])} pour la banque de guilde)"
            txt += f"\n🧾 <@{res['winner']}> paie {m(res['price'])} **en jeu** à un officier."
            await ch.send(txt)
    return res


@tasks.loop(seconds=5)
async def auction_clock():
    for aid in db.due_auctions():
        await close_auction(aid)


# ================================================================== soldes
@tree.command(name="bal", description="Voir ta balance (ou celle d'un membre)")
@app_commands.guild_only()
@app_commands.describe(membre="Le membre à regarder (toi si vide)")
async def solde(inter: discord.Interaction, membre: discord.Member | None = None):
    u = membre or inter.user
    g = inter.guild_id
    bal = db.balance(g, u.id)
    me = u.id == inter.user.id
    nombre = f"{abs(bal):,}".replace(",", " ")
    if bal > 0:
        color, signe = 0x2ECC71, "+"
        statut = ("La guilde te doit cette somme." if me else f"La guilde doit cette somme à {u.mention}.")
    elif bal < 0:
        color, signe = 0xE74C3C, "−"
        statut = ("Tu dois cette somme à la guilde : paie-la en jeu à un officier." if me
                  else f"{u.mention} doit cette somme à la guilde (à payer en jeu).")
    else:
        color, signe = 0x95A5A6, ""
        statut = "Tout est réglé ✅"
    e = discord.Embed(title="Balance", color=color,
                      description=f"## {signe}{nombre} {MONNAIE}\n{statut}")
    e.set_author(name=u.display_name, icon_url=u.display_avatar.url)
    link = db.get_link(g, u.id)
    e.add_field(name="⚔️ Personnage", value=f"**{link['player_name']}**" if link else "non lié (`/link`)")
    last = db.history(g, u.id, limit=1)
    if last:
        t = last[0]
        d = f"{t['delta']:+,}".replace(",", " ").replace("-", "−")
        e.add_field(name="🕒 Dernier mouvement", value=f"{d} : {t['reason']}\n<t:{int(t['at'])}:R>")
    e.set_footer(text="Loot Split • /historique pour tout le détail")
    files = []
    if os.path.exists(SILVER_PNG):
        files.append(discord.File(SILVER_PNG, filename="silver.png"))
        e.set_thumbnail(url="attachment://silver.png")
    await inter.response.send_message(embed=e, files=files,
                                      allowed_mentions=discord.AllowedMentions.none())


@tree.command(name="classement", description="Les plus riches de la guilde")
@app_commands.guild_only()
async def classement(inter: discord.Interaction):
    rows = db.leaderboard(inter.guild_id)
    if not rows:
        await inter.response.send_message("Personne n'a encore de solde.")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['user_id']}> : {m(r['amount'])}"
             for i, r in enumerate(rows)]
    bank = db.balance(inter.guild_id, BANQUE)
    total, n = db.players_total(inter.guild_id)
    e = discord.Embed(title="🏆 Classement", description="\n".join(lines), color=0xF1C40F)
    e.add_field(name="💰 Total chez les joueurs",
                value=f"{m(total)} ({n} joueur{'s' if n > 1 else ''})", inline=False)
    e.set_footer(text=f"Banque de guilde : {bank} {MONNAIE}")
    await inter.response.send_message(embed=e, allowed_mentions=discord.AllowedMentions.none())


@tree.command(name="historique", description="Les derniers mouvements d'argent")
@app_commands.guild_only()
@app_commands.describe(membre="Le membre à regarder (toi si vide)")
async def historique(inter: discord.Interaction, membre: discord.Member | None = None):
    u = membre or inter.user
    rows = db.history(inter.guild_id, u.id)
    if not rows:
        await inter.response.send_message("Aucun mouvement.", ephemeral=True)
        return
    lines = [f"<t:{int(r['at'])}:d> `{r['delta']:+}` {r['reason']}" for r in rows]
    e = discord.Embed(title=f"Historique de {u.display_name}", description="\n".join(lines))
    await inter.response.send_message(embed=e, ephemeral=True)


gestion = app_commands.Group(name="gestion", description="Gérer les soldes (officiers)",
                             guild_only=True, default_permissions=ADMIN)


@gestion.command(name="ajouter", description="Donner des pièces à un membre")
@app_commands.describe(membre="Qui", montant="Combien", raison="Pourquoi (optionnel)")
async def g_ajouter(inter: discord.Interaction, membre: discord.Member,
                    montant: app_commands.Range[int, 1], raison: str = "ajout officier"):
    new = db.add(inter.guild_id, membre.id, montant, f"{raison} (par {inter.user.display_name})")
    await inter.response.send_message(f"✅ +{m(montant)} pour {membre.mention}. Nouveau solde : {m(new)}")


@gestion.command(name="retirer", description="Retirer des pièces à un membre")
@app_commands.describe(membre="Qui", montant="Combien", raison="Pourquoi (optionnel)")
async def g_retirer(inter: discord.Interaction, membre: discord.Member,
                    montant: app_commands.Range[int, 1], raison: str = "retrait officier"):
    new = db.add(inter.guild_id, membre.id, -montant, f"{raison} (par {inter.user.display_name})")
    await inter.response.send_message(f"✅ -{m(montant)} pour {membre.mention}. Nouveau solde : {m(new)}")


@gestion.command(name="payer", description="La guilde a versé en jeu ce qu'elle doit à un membre")
@app_commands.describe(membre="Qui a reçu", montant="Combien (vide = tout son solde)")
async def g_payer(inter: discord.Interaction, membre: discord.Member,
                  montant: app_commands.Range[int, 1] | None = None):
    bal = db.balance(inter.guild_id, membre.id)
    if bal <= 0:
        await inter.response.send_message(f"La guilde ne doit rien à {membre.mention}.", ephemeral=True)
        return
    montant = min(montant or bal, bal)
    new = db.add(inter.guild_id, membre.id, -montant,
                 f"versé en jeu (par {inter.user.display_name})")
    await inter.response.send_message(
        f"💸 {membre.mention} a reçu {m(montant)} en jeu. Reste dû : {m(new)}")


@gestion.command(name="definir",description="Mettre le solde d'un membre à une valeur précise")
async def g_definir(inter: discord.Interaction, membre: discord.Member, montant: int):
    new = db.set_balance(inter.guild_id, membre.id, montant,
                         f"solde défini (par {inter.user.display_name})")
    await inter.response.send_message(f"✅ Solde de {membre.mention} : {m(new)}")


# =================================================================== raids
raid = app_commands.Group(name="raid", description="Gérer les raids (officiers)",
                          guild_only=True, default_permissions=ADMIN)


async def check_raid(inter, rid):
    r = db.get_raid(inter.guild_id, rid)
    if not r:
        await inter.response.send_message(f"Le raid #{rid} n'existe pas. Tape `/raid liste`.",
                                          ephemeral=True)
    return r


@raid.command(name="creer", description="Créer un raid")
@app_commands.describe(nom="Nom du raid, ex : Donjon du Dragon 05/12")
async def r_creer(inter: discord.Interaction, nom: str):
    rid = db.create_raid(inter.guild_id, nom)
    await inter.response.send_message(
        f"⚔️ Raid **#{rid} {nom}** créé !\nAjoute les participants avec `/raid vocal {rid}` "
        f"(tout ton salon vocal) ou `/raid ajouter {rid} @a @b @c`.")


@raid.command(name="ajouter", description="Ajouter des participants (mentionne-les)")
@app_commands.describe(raid_id="Numéro du raid", membres="Mentionne les membres : @a @b @c")
async def r_ajouter(inter: discord.Interaction, raid_id: int, membres: str):
    if not await check_raid(inter, raid_id):
        return
    ids = {int(x) for x in re.findall(r"<@!?(\d+)>", membres)}
    if not ids:
        await inter.response.send_message("Je n'ai trouvé aucune mention (@pseudo).", ephemeral=True)
        return
    n = db.add_members(raid_id, ids)
    await inter.response.send_message(
        f"✅ {n} participant(s) ajouté(s) au raid #{raid_id} "
        f"({len(db.members(raid_id))} au total).")


@raid.command(name="vocal", description="Ajouter tout le monde de ton salon vocal")
@app_commands.describe(raid_id="Numéro du raid")
async def r_vocal(inter: discord.Interaction, raid_id: int):
    if not await check_raid(inter, raid_id):
        return
    voice = getattr(inter.user, "voice", None)
    if not voice or not voice.channel:
        await inter.response.send_message("Rejoins d'abord le salon vocal du raid 🎧", ephemeral=True)
        return
    ids = [mb.id for mb in voice.channel.members if not mb.bot]
    n = db.add_members(raid_id, ids)
    await inter.response.send_message(
        f"✅ {n} participant(s) de **{voice.channel.name}** ajouté(s) au raid #{raid_id} "
        f"({len(db.members(raid_id))} au total).")


def battle_ids_from(lien):
    """Trouve les numéros de combat dans un lien albionbb / killboard (ou une liste de numéros)."""
    m_ids = re.search(r"ids=([\d,\s%C]+)", lien)
    if m_ids:
        text = m_ids.group(1).replace("%2C", ",").replace("%2c", ",")
    else:
        m_one = re.search(r"battles?/(\d+)", lien)
        text = m_one.group(1) if m_one else lien
    ids = []
    for x in re.findall(r"\d{6,}", text):
        if x not in ids:
            ids.append(x)
    return ids


def short_list(names, limit=1500):
    text = ", ".join(names)
    return text if len(text) <= limit else text[:limit].rsplit(", ", 1)[0] + ", …"


@raid.command(name="killboard", description="Ajouter les joueurs de la guilde présents sur un killboard")
@app_commands.describe(raid_id="Numéro du raid",
                       lien="Lien albionbb (ex : https://europe.albionbb.com/battles/multi?ids=1,2,3)")
async def r_killboard(inter: discord.Interaction, raid_id: int, lien: str):
    if not await check_raid(inter, raid_id):
        return
    s = need_settings(inter)
    if not s:
        await inter.response.send_message(
            "Dis-moi d'abord quelle est ta guilde : `/joueur config`.", ephemeral=True)
        return
    ids = battle_ids_from(lien)
    if not ids:
        await inter.response.send_message(
            "Je n'ai trouvé aucun numéro de combat dans ce lien.", ephemeral=True)
        return
    if len(ids) > 50:
        await inter.response.send_message("Maximum 50 combats à la fois.", ephemeral=True)
        return
    await inter.response.defer(thinking=True)

    found, missing = {}, []          # joueurs de la guilde vus : {id: nom}
    for bid in ids:
        try:
            players = await albion.battle_players(s["server"], bid)
        except albion.AlbionError as e:
            await inter.followup.send(f"⚠️ {e}")
            return
        if players is None:
            missing.append(bid)
            continue
        for pid, p in players.items():
            if p.get("guildId") == s["albion_guild_id"]:
                found[pid] = p.get("name", "?")

    if not found:
        await inter.followup.send(
            f"Aucun joueur de **{s['albion_guild_name']}** dans ce(s) combat(s). "
            f"Vérifie le lien et le serveur (`/joueur config`).")
        return

    linked, unlinked = set(), []
    for pid, name in found.items():
        row = db.link_of_player(inter.guild_id, pid)
        if row:
            linked.add(row["user_id"])
        else:
            unlinked.append(name)
    n = db.add_members(raid_id, linked)

    msg = (f"⚔️ {len(ids)} combat(s) lu(s) : **{len(found)}** joueur(s) de "
           f"**{s['albion_guild_name']}** trouvé(s).\n"
           f"✅ {n} participant(s) ajouté(s) au raid #{raid_id} "
           f"({len(db.members(raid_id))} au total).")
    if len(linked) > n:
        msg += f"\nℹ️ {len(linked) - n} étai(en)t déjà dans le raid."
    if unlinked:
        unlinked.sort(key=str.lower)
        msg += (f"\n\n❓ **{len(unlinked)} non lié(s)** à un compte Discord (pas ajoutés) :\n"
                f"{short_list(unlinked)}\n"
                f"Ils doivent faire `/link`, puis relance la commande "
                f"(ceux déjà ajoutés ne seront pas comptés deux fois).")
    if missing:
        msg += f"\n\n⚠️ Combat(s) introuvable(s) : {', '.join(missing)}"
    await inter.followup.send(msg, allowed_mentions=discord.AllowedMentions.none())

    # Un message qui tague tous les joueurs liés présents sur le killboard.
    if linked:
        tags = [f"<@{u}>" for u in sorted(linked)]
        chunk = f"📢 Présents sur le killboard (raid #{raid_id}) :"
        for t in tags:
            if len(chunk) + len(t) + 1 > 1900:
                await inter.followup.send(chunk, allowed_mentions=discord.AllowedMentions(users=True))
                chunk = ""
            chunk += " " + t
        await inter.followup.send(chunk.strip(), allowed_mentions=discord.AllowedMentions(users=True))


@raid.command(name="retirer", description="Retirer un participant")
async def r_retirer(inter: discord.Interaction, raid_id: int, membre: discord.Member):
    if not await check_raid(inter, raid_id):
        return
    ok = db.remove_member(raid_id, membre.id)
    await inter.response.send_message(
        f"✅ {membre.mention} retiré du raid #{raid_id}." if ok else "Il/elle n'était pas dans ce raid.",
        allowed_mentions=discord.AllowedMentions.none())


@raid.command(name="voir", description="Voir les participants d'un raid")
async def r_voir(inter: discord.Interaction, raid_id: int):
    r = await check_raid(inter, raid_id)
    if not r:
        return
    mem = db.members(raid_id)
    e = discord.Embed(title=f"⚔️ Raid #{r['id']} {r['name']}",
                      description=" ".join(f"<@{u}>" for u in mem) or "Aucun participant.")
    e.set_footer(text=f"{len(mem)} participants")
    await inter.response.send_message(embed=e, allowed_mentions=discord.AllowedMentions.none())


@raid.command(name="supprimer", description="Supprimer un raid (l'argent déjà partagé ne bouge pas)")
@app_commands.describe(raid_id="Numéro du raid", confirmer="Choisis « True » pour confirmer")
async def r_supprimer(inter: discord.Interaction, raid_id: int, confirmer: bool):
    r = await check_raid(inter, raid_id)
    if not r:
        return
    if not confirmer:
        await inter.response.send_message("Rien n'a été supprimé.", ephemeral=True)
        return
    res = db.delete_raid(inter.guild_id, raid_id)
    if res == "enchere_ouverte":
        await inter.response.send_message(
            f"Le raid #{raid_id} a une enchère en cours : termine-la ou annule-la d'abord "
            f"(`/enchere finir` ou `/enchere annuler`).", ephemeral=True)
        return
    await inter.response.send_message(
        f"🗑️ Raid **#{raid_id} {r['name']}** supprimé. Les soldes ne changent pas.")


@raid.command(name="liste",description="Les derniers raids")
async def r_liste(inter: discord.Interaction):
    rows = db.list_raids(inter.guild_id)
    txt = "\n".join(f"`#{r['id']}` {r['name']} : {r['n']} participants" for r in rows)
    await inter.response.send_message(txt or "Aucun raid pour l'instant.", ephemeral=True)


# ================================================================ enchères
enchere = app_commands.Group(name="enchere", description="Gérer les enchères (officiers)",
                             guild_only=True, default_permissions=ADMIN)


@enchere.command(name="lancer", description="Mettre un loot aux enchères (mises ou tirage au sort)")
@app_commands.describe(
    raid_id="Le raid où l'objet a été looté (ses membres se partagent l'argent)",
    nom="Nom de l'objet (ou « Loot du raid »)",
    mode="Enchère avec mises, ou prix fixe + tirage au sort parmi les inscrits",
    prix_min="Mises : mise de départ. Tirage : le prix fixe (si pas de total_loot)",
    duree_minutes="Durée avant la fin (ou avant le tirage)",
    pas="Mises : écart minimum entre deux mises",
    total_loot="Valeur totale du loot : le prix est calculé tout seul",
    reparations="Prix des réparations, retiré du total",
    remise="Remise retirée du total : Ville 18 % ou HO 22,5 %")
@app_commands.choices(
    mode=[app_commands.Choice(name="Enchère avec mises", value="mises"),
          app_commands.Choice(name="Prix fixe + tirage au sort", value="tirage")],
    remise=[app_commands.Choice(name="Ville (−18 %)", value="ville"),
            app_commands.Choice(name="HO (−22,5 %)", value="ho"),
            app_commands.Choice(name="Aucune", value="aucune")])
async def e_lancer(inter: discord.Interaction, raid_id: int, nom: str,
                   mode: app_commands.Choice[str] | None = None,
                   prix_min: app_commands.Range[int, 1] | None = None,
                   duree_minutes: app_commands.Range[int, 1, 1440] = 5,
                   pas: app_commands.Range[int, 1] = 5,
                   total_loot: app_commands.Range[int, 1] | None = None,
                   reparations: app_commands.Range[int, 0] = 0,
                   remise: app_commands.Choice[str] | None = None):
    if not await check_raid(inter, raid_id):
        return
    if not db.members(raid_id):
        await inter.response.send_message(
            f"Le raid #{raid_id} n'a aucun participant : ajoute-les d'abord.", ephemeral=True)
        return
    kind = mode.value if mode else "mises"
    rem = remise.value if remise and remise.value in REMISES else None
    if total_loot is None and (reparations or rem):
        await inter.response.send_message(
            "Pour utiliser les réparations ou la remise, indique aussi `total_loot`.", ephemeral=True)
        return
    if total_loot is not None:
        price = loot_price(total_loot, reparations, rem)
        if price < 1:
            await inter.response.send_message("Le prix calculé est trop petit.", ephemeral=True)
            return
    elif prix_min is not None:
        price = prix_min
    elif kind == "tirage":
        await inter.response.send_message(
            "Pour un tirage, indique le prix fixe (`prix_min`) ou le `total_loot`.", ephemeral=True)
        return
    else:
        price = 10
    aid = db.create_auction(inter.guild_id, raid_id, nom, price, pas, duree_minutes * 60,
                            mode=kind, loot_total=total_loot,
                            repairs=reparations if total_loot is not None else None, remise=rem)
    a = db.get_auction(aid)
    await inter.response.send_message(embed=auction_embed(a), view=auction_view(aid, kind))
    msg = await inter.original_response()
    db.set_message(aid, msg.channel.id, msg.id)


@enchere.command(name="ajouter", description="Ajouter un montant au total du loot d'un lootsplit en cours")
@app_commands.describe(enchere_id="Numéro de l'enchère ou du tirage (#)",
                       montant="Montant à ajouter au total du loot")
async def e_ajouter(inter: discord.Interaction, enchere_id: int,
                    montant: app_commands.Range[int, 1]):
    async with lock:
        before = db.get_auction(enchere_id, inter.guild_id)
        res, a = db.add_to_total(inter.guild_id, enchere_id, montant)
    msgs = {
        "absente": "Pas d'enchère ouverte avec ce numéro.",
        "sans_total": "Cette enchère a été lancée sans `total_loot` : il n'y a pas de total à compléter.",
        "deja_mise": "Quelqu'un a déjà misé : on ne peut plus changer le prix de départ.",
        "trop_petit": "Le prix calculé est trop petit.",
    }
    if res != "ok":
        await inter.response.send_message(msgs[res], ephemeral=True)
        return
    await refresh_message(a)
    quoi = "Prix fixe" if a["mode"] == "tirage" else "Mise de départ"
    await inter.response.send_message(
        f"➕ {m(montant)} ajouté au loot de **{a['item']}** (#{enchere_id}).\n"
        f"Total du loot : {m(before['loot_total'])} → {m(a['loot_total'])}\n"
        f"{quoi} : {m(before['min_bid'])} → {m(a['min_bid'])}")


@enchere.command(name="silverbag",
                 description="Ajouter des silverbags au payout (pas dans le prix du tab, partagés entre les joueurs)")
@app_commands.describe(enchere_id="Numéro de l'enchère ou du tirage (#)",
                       montant="Montant des silverbags à partager")
async def e_silverbag(inter: discord.Interaction, enchere_id: int,
                      montant: app_commands.Range[int, 1]):
    async with lock:
        res, a = db.add_silverbags(inter.guild_id, enchere_id, montant)
    if res != "ok":
        await inter.response.send_message("Pas d'enchère ouverte avec ce numéro.", ephemeral=True)
        return
    await refresh_message(a)
    n = len(db.members(a["raid_id"]))
    txt = (f"💰 {m(montant)} de silverbags ajouté au payout de **{a['item']}** (#{enchere_id}).\n"
           f"Total des silverbags : {m(a['silverbags'])}. Le prix du tab ne change pas "
           f"({m(a['min_bid'])}).")
    if n:
        txt += f"\nÀ la fin, ils seront partagés entre les {n} joueurs du raid, même si personne n'achète."
    await inter.response.send_message(txt)


@enchere.command(name="finir", description="Terminer une enchère tout de suite")
async def e_finir(inter: discord.Interaction, enchere_id: int):
    a = db.get_auction(enchere_id, inter.guild_id)
    if not a or a["status"] != "open":
        await inter.response.send_message("Pas d'enchère ouverte avec ce numéro.", ephemeral=True)
        return
    await inter.response.send_message(f"⏹️ Enchère #{enchere_id} terminée.", ephemeral=True)
    await close_auction(enchere_id)


@enchere.command(name="annuler", description="Annuler une enchère (personne ne paie)")
async def e_annuler(inter: discord.Interaction, enchere_id: int):
    a = db.get_auction(enchere_id, inter.guild_id)
    async with lock:
        ok = bool(a) and db.cancel(enchere_id)
    if not ok:
        await inter.response.send_message("Pas d'enchère ouverte avec ce numéro.", ephemeral=True)
        return
    await refresh_message(db.get_auction(enchere_id))
    await inter.response.send_message(f"❌ Enchère #{enchere_id} annulée.")


@enchere.command(name="reset", description="Effacer l'historique des enchères et repartir au n°1")
@app_commands.describe(confirmer="Choisis « True » pour confirmer")
async def e_reset(inter: discord.Interaction, confirmer: bool):
    if not confirmer:
        await inter.response.send_message("Rien n'a été effacé.", ephemeral=True)
        return
    async with lock:
        res, n = db.reset_auctions(inter.guild_id)
    if res == "enchere_ouverte":
        await inter.response.send_message(
            "Il reste des enchères en cours : termine-les ou annule-les d'abord (`/encheres`).",
            ephemeral=True)
        return
    await inter.response.send_message(
        f"🧹 {n} enchère(s) effacée(s). La prochaine sera la **#1**. Les balances ne changent pas.")


@tree.command(name="encherir",description="Miser sur une enchère")
@app_commands.guild_only()
@app_commands.describe(enchere_id="Numéro de l'enchère (#)", montant="Ta mise")
async def encherir(inter: discord.Interaction, enchere_id: int, montant: app_commands.Range[int, 1]):
    await do_bid(inter, enchere_id, montant)


@tree.command(name="encheres", description="Voir les enchères en cours")
@app_commands.guild_only()
async def encheres(inter: discord.Interaction):
    rows = db.open_auctions(inter.guild_id)
    if not rows:
        await inter.response.send_message("Aucune enchère en cours.", ephemeral=True)
        return
    lines = []
    for a in rows:
        if a["mode"] == "tirage":
            n = len(db.entries(a["id"]))
            lines.append(f"`#{a['id']}` 🎲 **{a['item']}** : tirage à prix fixe {m(a['min_bid'])}, "
                         f"{n} inscrit(s), tirage <t:{int(a['end_at'])}:R>")
            continue
        top = db.top_bid(a["id"])
        best = f"{m(top['amount'])} (<@{top['user_id']}>)" if top else "aucune mise"
        lines.append(f"`#{a['id']}` **{a['item']}** : {best}, fin <t:{int(a['end_at'])}:R>")
    await inter.response.send_message(embed=discord.Embed(title="Enchères en cours",
                                                          description="\n".join(lines)),
                                      ephemeral=True)


# ===================================================== liens joueurs Albion
async def set_role(guild: discord.Guild, user_id: int, give: bool):
    """Donne ou retire le rôle membre (si un rôle est réglé). Renvoie un petit avertissement ou ''."""
    s = db.get_settings(guild.id)
    if not s or not s["role_id"]:
        return ""
    role = guild.get_role(s["role_id"])
    if not role:
        return "\n⚠️ Le rôle membre réglé n'existe plus."
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
        if give:
            await member.add_roles(role, reason="lien Albion")
        else:
            await member.remove_roles(role, reason="lien Albion retiré")
    except discord.NotFound:
        return ""
    except discord.Forbidden:
        return (f"\n⚠️ Je n'ai pas pu changer le rôle {role.mention} : mets le rôle du bot "
                f"**au-dessus** de ce rôle, et donne-lui la permission « Gérer les rôles ».")
    return ""


def need_settings(inter):
    s = db.get_settings(inter.guild_id)
    return s if s and s["albion_guild_id"] else None


async def do_link(inter: discord.Interaction, target: discord.abc.User, pseudo: str, force=False):
    """Cherche le personnage dans Albion et le lie au compte Discord."""
    s = need_settings(inter)
    if not s:
        await inter.followup.send("Un officier doit d'abord régler la guilde avec `/joueur config`.",
                                  ephemeral=True)
        return
    try:
        p = await albion.find_player(s["server"], pseudo.strip())
    except albion.AlbionError as e:
        await inter.followup.send(f"⏳ {e}", ephemeral=True)
        return
    if not p:
        await inter.followup.send(
            f"Je ne trouve pas le personnage **{pseudo}** sur le serveur "
            f"{albion.SERVER_NAMES[s['server']]}. Vérifie l'orthographe exacte.\n"
            f"(Un personnage tout neuf peut mettre quelques heures à apparaître.)", ephemeral=True)
        return
    if (p["GuildId"] != s["albion_guild_id"] and not force
            and not await albion.confirm_in_guild(s["server"], p, s["albion_guild_id"])):
        where = f"dans la guilde **{p['GuildName']}**" if p.get("GuildName") else "sans guilde"
        await inter.followup.send(
            f"**{p['Name']}** est {where}, pas dans **{s['albion_guild_name']}**.\n"
            f"Si tu viens d'arriver, l'API d'Albion peut avoir un peu de retard : réessaie plus tard.",
            ephemeral=True)
        return
    res, extra = db.link(inter.guild_id, target.id, p["Id"], p["Name"], inter.user.id)
    if res == "pris":
        await inter.followup.send(
            f"**{p['Name']}** est déjà lié à <@{extra}>. Si c'est un changement de compte Discord, "
            f"un officier peut utiliser `/joueur transferer`.", ephemeral=True)
        return
    if res == "deja":
        who_ = "Ton compte est" if target.id == inter.user.id else f"Le compte de {target.mention} est"
        await inter.followup.send(f"✅ {who_} déjà lié à **{extra}**.", ephemeral=True)
        return
    warn = await set_role(inter.guild, target.id, True)
    if res == "change":
        txt = f"🔁 {target.mention} passe de **{extra}** à **{p['Name']}**. Son solde ne change pas."
    else:
        txt = f"🔗 {target.mention} est lié à **{p['Name']}** ({s['albion_guild_name']})."
    await inter.followup.send(txt + warn)


@tree.command(name="link", description="Lier ton compte Discord à ton personnage Albion")
@app_commands.guild_only()
@app_commands.describe(pseudo="Ton pseudo exact dans Albion")
async def link_cmd(inter: discord.Interaction, pseudo: str):
    await inter.response.defer(thinking=True)
    await do_link(inter, inter.user, pseudo)


@tree.command(name="delink", description="Retirer le lien avec ton personnage Albion")
@app_commands.guild_only()
async def delink_cmd(inter: discord.Interaction):
    old = db.delink(inter.guild_id, inter.user.id, inter.user.id)
    if not old:
        await inter.response.send_message("Tu n'es lié à aucun personnage.", ephemeral=True)
        return
    warn = await set_role(inter.guild, inter.user.id, False)
    await inter.response.send_message(
        f"✂️ Tu n'es plus lié à **{old['player_name']}**. Ton solde est gardé.{warn}", ephemeral=True)


@tree.command(name="profil", description="Personnage lié, solde et anciens personnages")
@app_commands.guild_only()
@app_commands.describe(membre="Le membre à regarder (toi si vide)")
async def profil(inter: discord.Interaction, membre: discord.Member | None = None):
    u = membre or inter.user
    link = db.get_link(inter.guild_id, u.id)
    bal = db.balance(inter.guild_id, u.id)
    e = discord.Embed(title=f"Profil de {u.display_name}", color=0x3498DB)
    e.add_field(name="Personnage", value=f"**{link['player_name']}**" if link else "non lié")
    e.add_field(name="Solde", value=f"doit {m(-bal)}" if bal < 0 else m(bal))
    hist = db.link_history(inter.guild_id, u.id)
    if hist:
        e.add_field(name="Historique des personnages", inline=False, value="\n".join(
            f"<t:{int(h['at'])}:d> {h['action']} : {h['player_name']}" for h in hist))
    await inter.response.send_message(embed=e, ephemeral=True)


joueur = app_commands.Group(name="joueur", description="Liens Discord / Albion (officiers)",
                            guild_only=True, default_permissions=ADMIN)


@joueur.command(name="config", description="Régler la guilde Albion (à faire une fois)")
@app_commands.describe(serveur="Serveur Albion", guilde="Nom exact de la guilde dans Albion",
                       role="Rôle Discord à donner aux membres liés (optionnel)")
@app_commands.choices(serveur=[app_commands.Choice(name=v, value=k)
                               for k, v in albion.SERVER_NAMES.items()])
async def j_config(inter: discord.Interaction, serveur: app_commands.Choice[str], guilde: str,
                   role: discord.Role | None = None):
    await inter.response.defer(thinking=True, ephemeral=True)
    try:
        g = await albion.find_guild(serveur.value, guilde.strip())
    except albion.AlbionError as e:
        await inter.followup.send(f"⏳ {e}", ephemeral=True)
        return
    if not g:
        await inter.followup.send(f"Je ne trouve pas la guilde **{guilde}** sur le serveur "
                                  f"{serveur.name}. Vérifie le nom exact.", ephemeral=True)
        return
    db.set_settings(inter.guild_id, serveur.value, g["Id"], g["Name"], role.id if role else None)
    txt = f"✅ Guilde réglée : **{g['Name']}** ({serveur.name})."
    if role:
        txt += f"\nLes membres liés recevront le rôle {role.mention}."
    txt += "\nLes joueurs peuvent maintenant taper `/link <pseudo>`."
    await inter.followup.send(txt, ephemeral=True)


@joueur.command(name="link", description="Lier un membre à un personnage (même hors guilde)")
@app_commands.describe(membre="Le membre Discord", pseudo="Son pseudo exact dans Albion")
async def j_link(inter: discord.Interaction, membre: discord.Member, pseudo: str):
    await inter.response.defer(thinking=True)
    await do_link(inter, membre, pseudo, force=True)


@joueur.command(name="delink", description="Retirer le lien d'un membre")
async def j_delink(inter: discord.Interaction, membre: discord.Member):
    old = db.delink(inter.guild_id, membre.id, inter.user.id, "délié par un officier")
    if not old:
        await inter.response.send_message(f"{membre.mention} n'est lié à aucun personnage.",
                                          ephemeral=True)
        return
    warn = await set_role(inter.guild, membre.id, False)
    await inter.response.send_message(
        f"✂️ {membre.mention} n'est plus lié à **{old['player_name']}**. Son solde est gardé.{warn}")


@joueur.command(name="transferer",
                description="Un joueur a changé de compte Discord : déplacer solde, raids et lien")
@app_commands.describe(ancien="L'ancien compte Discord", nouveau="Le nouveau compte Discord")
async def j_transferer(inter: discord.Interaction, ancien: discord.User, nouveau: discord.Member):
    if ancien.id == nouveau.id or nouveau.bot:
        await inter.response.send_message("Choisis deux comptes différents.", ephemeral=True)
        return
    async with lock:
        r = db.transfer_account(inter.guild_id, ancien.id, nouveau.id, inter.user.id)
    warn = ""
    if r["character"]:
        warn = await set_role(inter.guild, nouveau.id, True)
    txt = (f"🔀 Transfert de {ancien.mention} vers {nouveau.mention} :\n"
           f"• solde déplacé : {m(r['balance'])}\n• raids : {r['raids']}\n")
    txt += (f"• personnage : **{r['character']}**" if r["character"]
            else "• personnage : aucun déplacé (l'ancien n'en avait pas, ou le nouveau en a déjà un)")
    await inter.response.send_message(txt + warn)


@joueur.command(name="liste", description="Tous les membres liés")
async def j_liste(inter: discord.Interaction):
    rows = db.all_links(inter.guild_id)
    if not rows:
        await inter.response.send_message("Personne n'est lié pour l'instant.", ephemeral=True)
        return
    lines = [f"**{r['player_name']}** : <@{r['user_id']}>" for r in rows]
    chunks, cur = [], ""
    for line in lines:  # un message Discord est limité en taille
        if len(cur) + len(line) > 3800:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    await inter.response.send_message(
        embed=discord.Embed(title=f"🔗 {len(rows)} membres liés", description=chunks[0]),
        ephemeral=True)
    for c in chunks[1:]:
        await inter.followup.send(embed=discord.Embed(description=c), ephemeral=True)


@joueur.command(name="supprimer", description="Effacer un joueur du bot (lien, solde, raids)")
@app_commands.describe(membre="Le joueur (marche aussi s'il a quitté le Discord : colle son ID)",
                       confirmer="Choisis « True » pour confirmer")
async def j_supprimer(inter: discord.Interaction, membre: discord.User, confirmer: bool):
    g = inter.guild_id
    link = db.get_link(g, membre.id)
    bal = db.balance(g, membre.id)
    if not confirmer:
        await inter.response.send_message("Rien n'a été effacé.", ephemeral=True)
        return
    await inter.response.defer(thinking=True)
    async with lock:
        r = db.remove_player(g, membre.id)
    warn = await set_role(inter.guild, membre.id, False) if link else ""
    for aid in r["auctions"]:  # ses mises en cours disparaissent : on met les enchères à jour
        await refresh_message(db.get_auction(aid))
    txt = f"🗑️ {membre.mention} a été effacé du bot."
    if r["character"]:
        txt += f"\n• personnage délié : **{r['character']}**"
    if bal < 0:
        txt += f"\n• ⚠️ il devait {m(-bal)} à la guilde (dette effacée)"
    elif bal > 0:
        txt += f"\n• ⚠️ la guilde lui devait {m(bal)} (effacé)"
    if r["raids"]:
        txt += f"\n• retiré de {r['raids']} raid(s)"
    if r["auctions"]:
        txt += f"\n• ses mises sur {len(r['auctions'])} enchère(s) en cours ont été retirées"
    await inter.followup.send(txt + warn, allowed_mentions=discord.AllowedMentions.none())


# ================================================================ rôles-réaction
ROLE_COLOR = 0x5865F2
DEFAULT_PANEL_TITLE = "Utilise les boutons ci-dessous pour obtenir tes rôles !"
DEFAULT_PANEL_TEXT = "Tu peux retirer un rôle en cliquant de nouveau sur le bouton"
STYLES = {"vert": discord.ButtonStyle.success, "rouge": discord.ButtonStyle.danger,
          "bleu": discord.ButtonStyle.primary, "gris": discord.ButtonStyle.secondary}
COULEURS = [app_commands.Choice(name=n, value=n) for n in ("vert", "rouge", "bleu", "gris")]


def panel_message_kwargs(p):
    """Le message du panneau : un titre, un encadré avec une image, et les boutons."""
    e = discord.Embed(description=f"### __{p['description'] or DEFAULT_PANEL_TEXT}__", color=ROLE_COLOR)
    guild = client.get_guild(p["guild_id"])
    image = p["image"] or (guild.icon.url if guild and guild.icon else None)
    if image:
        e.set_thumbnail(url=image)
    if not db.panel_buttons(p["id"]):
        e.set_footer(text="Aucun rôle pour l'instant.")
    return dict(content=f"## __{p['title'] or DEFAULT_PANEL_TITLE}__", embed=e, view=panel_view(p["id"]))


class RoleButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"rr:(?P<pid>\d+):(?P<rid>\d+)"):
    """Bouton qui donne / retire un rôle. Il marche même après un redémarrage du bot."""

    def __init__(self, pid: int, rid: int, label: str = "Rôle", emoji: str | None = None,
                 style: str | None = "vert"):
        super().__init__(discord.ui.Button(label=label[:80], emoji=emoji or None,
                                           style=STYLES.get(style or "vert", discord.ButtonStyle.success),
                                           custom_id=f"rr:{pid}:{rid}"))
        self.pid, self.rid = pid, rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["pid"]), int(match["rid"]))

    async def callback(self, interaction: discord.Interaction):
        if not db.panel_has_role(self.pid, self.rid):
            await interaction.response.send_message("Ce rôle n'est plus proposé ici.", ephemeral=True)
            return
        role = interaction.guild.get_role(self.rid)
        if role is None:
            await interaction.response.send_message("Ce rôle n'existe plus sur le serveur.", ephemeral=True)
            return
        member = interaction.user
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Rôle-réaction")
                msg = f"➖ Le rôle {role.mention} t'a été retiré."
            else:
                await member.add_roles(role, reason="Rôle-réaction")
                msg = f"✅ Tu as reçu le rôle {role.mention}."
        except discord.Forbidden:
            msg = ("Je n'ai pas le droit de donner ce rôle. Un officier doit mettre mon rôle "
                   "**au-dessus** de celui-ci et me donner la permission **Gérer les rôles**.")
        await interaction.response.send_message(msg, ephemeral=True)


def panel_view(pid):
    v = discord.ui.View(timeout=None)
    for b in db.panel_buttons(pid):
        label = b["label"] or str(b["role_id"])
        v.add_item(RoleButton(pid, b["role_id"], label, b["emoji"], b["style"]))
    return v


async def panel_message(p):
    ch = client.get_channel(p["channel_id"])
    if ch is None or not p["message_id"]:
        return None
    try:
        return await ch.fetch_message(p["message_id"])
    except (discord.NotFound, discord.Forbidden):
        return None


async def refresh_panel(p):
    """Met à jour le message du panneau. Renvoie False s'il a disparu."""
    msg = await panel_message(p)
    if msg is None:
        return False
    await msg.edit(**panel_message_kwargs(p))
    return True


roles = app_commands.Group(name="roles", description="Rôles-réaction avec boutons (officiers)",
                           guild_only=True, default_permissions=ADMIN)


async def check_panel(inter, pid):
    p = db.get_panel(pid, inter.guild_id)
    if not p:
        await inter.response.send_message(f"Panneau #{pid} introuvable. Voir `/roles liste`.", ephemeral=True)
    return p


def good_image(url):
    return url is None or url == "" or url.startswith(("https://", "http://"))


@roles.command(name="creer", description="Poster un panneau de rôles dans un salon")
@app_commands.describe(salon="Le salon où mettre le message",
                       titre="Le titre au-dessus (facultatif)",
                       texte="Le texte dans l'encadré (facultatif)",
                       image="Lien d'une image à droite (le logo du serveur si vide)")
async def ro_creer(inter: discord.Interaction, salon: discord.TextChannel,
                   titre: app_commands.Range[str, 1, 200] | None = None,
                   texte: app_commands.Range[str, 1, 1000] | None = None,
                   image: str | None = None):
    perms = salon.permissions_for(inter.guild.me)
    if not (perms.send_messages and perms.embed_links and perms.view_channel):
        await inter.response.send_message(
            f"Je ne peux pas écrire dans {salon.mention} (il me faut Voir le salon, Envoyer des messages "
            "et Intégrer des liens).", ephemeral=True)
        return
    if not good_image(image):
        await inter.response.send_message("L'image doit être un lien qui commence par https://", ephemeral=True)
        return
    await inter.response.defer(ephemeral=True)
    pid = db.create_panel(inter.guild_id, salon.id, titre, texte)
    if image:
        db.update_panel_text(pid, image=image)
    try:
        msg = await salon.send(**panel_message_kwargs(db.get_panel(pid)))
    except discord.HTTPException:
        db.delete_panel(pid)
        await inter.followup.send("Discord a refusé le message (vérifie le lien de l'image).", ephemeral=True)
        return
    db.set_panel_message(pid, salon.id, msg.id)
    await inter.followup.send(
        f"✅ Panneau **#{pid}** posté dans {salon.mention}.\n"
        f"Ajoute des rôles avec `/roles ajouter panneau_id:{pid} role:@Rôle`.", ephemeral=True)


@roles.command(name="ajouter", description="Ajouter (ou modifier) un bouton de rôle sur un panneau")
@app_commands.describe(panneau_id="Le numéro du panneau", role="Le rôle à donner",
                       texte="Le texte du bouton (le nom du rôle si vide)",
                       emoji="Un emoji pour le bouton (facultatif)",
                       couleur="La couleur du bouton (vert si vide)")
@app_commands.choices(couleur=COULEURS)
async def ro_ajouter(inter: discord.Interaction, panneau_id: int, role: discord.Role,
                     texte: app_commands.Range[str, 1, 80] | None = None, emoji: str | None = None,
                     couleur: app_commands.Choice[str] | None = None):
    p = await check_panel(inter, panneau_id)
    if not p:
        return
    me = inter.guild.me
    if role.is_default() or role.managed:
        await inter.response.send_message("Ce rôle ne peut pas être donné par un bouton.", ephemeral=True)
        return
    if not me.guild_permissions.manage_roles:
        await inter.response.send_message(
            "Il me manque la permission **Gérer les rôles** (Paramètres du serveur → Rôles → mon rôle).",
            ephemeral=True)
        return
    if role >= me.top_role:
        await inter.response.send_message(
            f"Le rôle {role.mention} est au-dessus de mon rôle. Dans Paramètres du serveur → Rôles, "
            f"glisse mon rôle **au-dessus** de {role.mention}, puis réessaie.",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        return
    if role.permissions.administrator or role.permissions.manage_guild:
        await inter.response.send_message(
            "Par sécurité, je ne propose pas un rôle d'officier ou d'administrateur en libre-service.",
            ephemeral=True)
        return
    buttons = db.panel_buttons(panneau_id)
    if len(buttons) >= 25 and not db.panel_has_role(panneau_id, role.id):
        await inter.response.send_message("Un panneau peut avoir 25 boutons au maximum.", ephemeral=True)
        return
    emoji = emoji.strip() if emoji else None
    old = next((b for b in buttons if b["role_id"] == role.id), None)
    status = db.set_panel_button(panneau_id, role.id, texte or role.name[:80], emoji,
                                 couleur.value if couleur else (old["style"] if old else "vert"))
    await inter.response.defer(ephemeral=True)
    try:
        ok = await refresh_panel(db.get_panel(panneau_id))
    except discord.HTTPException:
        # emoji refusé par Discord : on remet comme avant
        if old:
            db.set_panel_button(panneau_id, role.id, old["label"], old["emoji"], old["style"])
        else:
            db.remove_panel_button(panneau_id, role.id)
        await inter.followup.send("Discord a refusé cet emoji. Utilise un emoji normal (ex. ⚔️) "
                                  "ou un emoji de ce serveur.", ephemeral=True)
        return
    txt = (f"✅ Bouton {'ajouté' if status == 'ajoute' else 'modifié'} : {role.mention} "
           f"sur le panneau #{panneau_id}.")
    if not ok:
        txt += f"\n⚠️ Le message du panneau a disparu : utilise `/roles reposter panneau_id:{panneau_id}`."
    await inter.followup.send(txt, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@roles.command(name="retirer", description="Enlever un bouton de rôle d'un panneau")
@app_commands.describe(panneau_id="Le numéro du panneau", role="Le rôle à enlever du panneau")
async def ro_retirer(inter: discord.Interaction, panneau_id: int, role: discord.Role):
    p = await check_panel(inter, panneau_id)
    if not p:
        return
    if not db.remove_panel_button(panneau_id, role.id):
        await inter.response.send_message("Ce rôle n'est pas sur ce panneau.", ephemeral=True)
        return
    await inter.response.defer(ephemeral=True)
    await refresh_panel(p)
    await inter.followup.send(
        f"➖ {role.mention} n'est plus sur le panneau #{panneau_id}. Les membres qui l'ont le gardent.",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@roles.command(name="modifier", description="Changer le titre, le texte ou l'image d'un panneau")
@app_commands.describe(panneau_id="Le numéro du panneau", titre="Nouveau titre au-dessus",
                       texte="Nouveau texte dans l'encadré",
                       image="Nouveau lien d'image (écris « aucune » pour remettre le logo du serveur)")
async def ro_modifier(inter: discord.Interaction, panneau_id: int,
                      titre: app_commands.Range[str, 1, 200] | None = None,
                      texte: app_commands.Range[str, 1, 1000] | None = None,
                      image: str | None = None):
    p = await check_panel(inter, panneau_id)
    if not p:
        return
    if image and image.lower() == "aucune":
        image = ""
    if not good_image(image):
        await inter.response.send_message("L'image doit être un lien qui commence par https://", ephemeral=True)
        return
    await inter.response.defer(ephemeral=True)
    old = dict(p)
    db.update_panel_text(panneau_id, titre, texte, image)
    try:
        ok = await refresh_panel(db.get_panel(panneau_id))
    except discord.HTTPException:
        db.update_panel_text(panneau_id, old["title"], old["description"], old["image"] or "")
        await inter.followup.send("Discord a refusé ce changement (vérifie le lien de l'image).", ephemeral=True)
        return
    await inter.followup.send("✅ Panneau mis à jour." if ok else
                              f"⚠️ Le message a disparu : `/roles reposter panneau_id:{panneau_id}`.",
                              ephemeral=True)


@roles.command(name="reposter", description="Reposter un panneau (si le message a été supprimé ou pour le déplacer)")
@app_commands.describe(panneau_id="Le numéro du panneau", salon="Nouveau salon (le même si vide)")
async def ro_reposter(inter: discord.Interaction, panneau_id: int, salon: discord.TextChannel | None = None):
    p = await check_panel(inter, panneau_id)
    if not p:
        return
    ch = salon or client.get_channel(p["channel_id"])
    if ch is None:
        await inter.response.send_message("Indique un salon.", ephemeral=True)
        return
    await inter.response.defer(ephemeral=True)
    old = await panel_message(p)
    msg = await ch.send(**panel_message_kwargs(p))
    db.set_panel_message(panneau_id, ch.id, msg.id)
    if old:
        try:
            await old.delete()
        except discord.HTTPException:
            pass
    await inter.followup.send(f"✅ Panneau #{panneau_id} reposté dans {ch.mention}.", ephemeral=True)


@roles.command(name="liste", description="Voir tous les panneaux de rôles")
async def ro_liste(inter: discord.Interaction):
    ps = db.panels(inter.guild_id)
    if not ps:
        await inter.response.send_message("Aucun panneau. Crée-en un avec `/roles creer`.", ephemeral=True)
        return
    lines = []
    for p in ps:
        rs = " ".join(f"<@&{b['role_id']}>" for b in db.panel_buttons(p["id"])) or "aucun rôle"
        lines.append(f"**#{p['id']}** {p['title'] or DEFAULT_PANEL_TITLE} — <#{p['channel_id']}> — {rs}")
    await inter.response.send_message("\n".join(lines)[:2000], ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())


@roles.command(name="supprimer", description="Supprimer un panneau et son message (les membres gardent leurs rôles)")
@app_commands.describe(panneau_id="Le numéro du panneau", confirmer="Mets True pour confirmer")
async def ro_supprimer(inter: discord.Interaction, panneau_id: int, confirmer: bool):
    p = await check_panel(inter, panneau_id)
    if not p:
        return
    if not confirmer:
        await inter.response.send_message("Mets `confirmer:True` pour supprimer le panneau.", ephemeral=True)
        return
    await inter.response.defer(ephemeral=True)
    msg = await panel_message(p)
    if msg:
        try:
            await msg.delete()
        except discord.HTTPException:
            pass
    db.delete_panel(panneau_id)
    await inter.followup.send(f"🗑️ Panneau #{panneau_id} supprimé. Les membres gardent leurs rôles.",
                              ephemeral=True)


# ================================================================ objectifs (vortex, orbes, nodes)
RARETES = {  # nom affiché, couleur
    "peu_commun": ("Peu Commun", 0x2ECC71),
    "rare": ("Rare", 0x3498DB),
    "epique": ("Épique", 0x9B59B6),
    "legendaire": ("Légendaire", 0xF1C40F),
}
RARETE_CHOIX = [app_commands.Choice(name=v[0], value=k) for k, v in RARETES.items()]
TIERS = {"4.4": 0x3B82F6, "5.4": 0xE74C3C, "6.4": 0xE67E22, "7.4": 0xF1C40F, "8.4": 0xECF0F1}
TIER_CHOIX = [app_commands.Choice(name=t, value=t) for t in TIERS]
RESSOURCES = {"bois": ("Bois", "🪵"), "minerai": ("Minerai", "⛏️"), "pierre": ("Pierre", "🪨"),
              "fibre": ("Fibre", "🌿"), "peau": ("Peau", "🦌")}
RESSOURCE_CHOIX = [app_commands.Choice(name=v[0], value=k) for k, v in RESSOURCES.items()]
OBJ_TYPES = {"vortex": ("🌀", "Vortex de puissance"), "orbe": ("🔮", "Orbe de puissance"),
             "node": ("⛏️", "Node de ressource")}


def parse_timer(txt):
    """'25' = 25 min · '25m' · '1h20' · '1h' · '45s' · '12:30' = 12 min 30 · '1:05:00' = 1 h 05.
    Renvoie un nombre de secondes, ou None si on ne comprend pas."""
    t = txt.strip().lower().replace(" ", "")
    if not t:
        return None
    if re.fullmatch(r"\d+", t):
        return int(t) * 60
    if re.fullmatch(r"\d+:\d{1,2}", t):
        a, b = t.split(":")
        return int(a) * 60 + int(b)
    if re.fullmatch(r"\d+:\d{1,2}:\d{1,2}", t):
        h, mi, se = t.split(":")
        return int(h) * 3600 + int(mi) * 60 + int(se)
    mt = re.fullmatch(r"(\d+)h(\d+)", t)  # 1h20
    if mt:
        return int(mt[1]) * 3600 + int(mt[2]) * 60
    mt = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)(?:min|mn|m))?(?:(\d+)s)?", t)
    if mt and any(mt.groups()):
        h, mi, se = (int(x) if x else 0 for x in mt.groups())
        return h * 3600 + mi * 60 + se
    return None


def objective_title(o):
    emoji, name = OBJ_TYPES[o["kind"]]
    if o["kind"] == "node":
        res = RESSOURCES.get(o["resource"])
        return f"{res[1] if res else emoji} Node {o['tier']}" + (f" : {res[0]}" if res else "")
    return f"{emoji} {name} {RARETES[o['rarity']][0]}"


def objective_embed(o):
    color = TIERS.get(o["tier"], 0x95A5A6) if o["kind"] == "node" else RARETES[o["rarity"]][1]
    if o["status"] != "open":
        color = 0x4F545C
    e = discord.Embed(title=objective_title(o), color=color)
    e.add_field(name="📍 Zone", value=o["zone"])
    if o["status"] == "open":
        if o["end_at"]:
            e.add_field(name="⏳ Fin", value=f"<t:{int(o['end_at'])}:R> (à <t:{int(o['end_at'])}:t>)")
        else:
            e.add_field(name="⏳ Fin", value="timer non indiqué")
    else:
        e.add_field(name="⏳ Statut", value="✅ Pris / terminé" if o["status"] == "done" else "⌛ Timer fini")
    e.add_field(name="👤 Signalé par", value=f"<@{o['user_id']}>")
    if o["note"]:
        e.add_field(name="📝 Note", value=o["note"], inline=False)
    e.set_footer(text=f"Objectif #{o['id']} • /objectif pour en signaler un")
    return e


class ObjButton(discord.ui.DynamicItem[discord.ui.Button], template=r"obj:(?P<oid>\d+)"):
    """Bouton « Pris / terminé » sous un objectif. Marche après un redémarrage."""

    def __init__(self, oid: int):
        super().__init__(discord.ui.Button(label="Pris / terminé", emoji="✅",
                                           style=discord.ButtonStyle.secondary, custom_id=f"obj:{oid}"))
        self.oid = oid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["oid"]))

    async def callback(self, interaction: discord.Interaction):
        o = db.get_objective(self.oid, interaction.guild_id)
        if not o or o["status"] != "open":
            await interaction.response.send_message("Cet objectif est déjà terminé.", ephemeral=True)
            return
        officer = interaction.user.guild_permissions.manage_guild
        if interaction.user.id != o["user_id"] and not officer:
            await interaction.response.send_message(
                "Seul celui qui l'a signalé (ou un officier) peut le marquer terminé.", ephemeral=True)
            return
        db.close_objective(self.oid, "done")
        o = db.get_objective(self.oid)
        await interaction.response.edit_message(embed=objective_embed(o), view=None)


def objective_view(oid):
    v = discord.ui.View(timeout=None)
    v.add_item(ObjButton(oid))
    return v


async def end_objective(oid, status):
    if not db.close_objective(oid, status):
        return
    o = db.get_objective(oid)
    ch = client.get_channel(o["channel_id"])
    if ch is None or not o["message_id"]:
        return
    try:
        msg = await ch.fetch_message(o["message_id"])
        await msg.edit(embed=objective_embed(o), view=None)
    except discord.HTTPException:
        pass


@tasks.loop(seconds=15)
async def objective_clock():
    for oid in db.due_objectives():
        await end_objective(oid, "expired")
    for oid in db.stale_objectives():
        await end_objective(oid, "expired")


@objective_clock.before_loop
async def _wait_ready():
    await client.wait_until_ready()


objectif = app_commands.Group(name="objectif", description="Signaler un vortex, un orbe ou un node",
                              guild_only=True)


async def post_objective(inter, kind, zone, timer, note, rarity=None, tier=None, resource=None):
    cfg = db.obj_config(inter.guild_id)
    ch = inter.guild.get_channel(cfg["channel_id"]) if cfg else None
    if ch is None:
        await inter.response.send_message(
            "Aucun salon d'objectifs n'est réglé. Un officier doit faire `/salon-objectifs`.", ephemeral=True)
        return
    end_at = None
    if timer:
        secs = parse_timer(timer)
        if secs is None or secs <= 0 or secs > 24 * 3600:
            await inter.response.send_message(
                "Je ne comprends pas le timer. Exemples : `25` (minutes), `1h20`, `12:30` (12 min 30), `45s`.",
                ephemeral=True)
            return
        end_at = time.time() + secs
    oid = db.add_objective(inter.guild_id, ch.id, kind, rarity, tier, resource, zone[:100],
                           note[:300] if note else None, inter.user.id, end_at)
    o = db.get_objective(oid)
    role = inter.guild.get_role(cfg["role_id"]) if cfg["role_id"] else None
    try:
        msg = await ch.send(content=role.mention if role else None, embed=objective_embed(o),
                            view=objective_view(oid),
                            allowed_mentions=discord.AllowedMentions(roles=[role] if role else []))
    except discord.HTTPException:
        db.close_objective(oid, "expired")
        await inter.response.send_message(f"Je ne peux pas écrire dans {ch.mention}.", ephemeral=True)
        return
    db.set_objective_message(oid, msg.id)
    await inter.response.send_message(f"✅ Signalé dans {ch.mention} : **{objective_title(o)}** à {o['zone']}.",
                                      ephemeral=True)


@objectif.command(name="vortex", description="Signaler un vortex de puissance")
@app_commands.describe(rarete="La rareté du vortex", zone="La zone (ex. Murdergulch Cross)",
                       timer="Temps restant : 25 (minutes), 1h20, 12:30... (facultatif)",
                       note="Une précision (facultatif)")
@app_commands.choices(rarete=RARETE_CHOIX)
async def o_vortex(inter: discord.Interaction, rarete: app_commands.Choice[str],
                   zone: app_commands.Range[str, 1, 100], timer: str | None = None,
                   note: app_commands.Range[str, 1, 300] | None = None):
    await post_objective(inter, "vortex", zone, timer, note, rarity=rarete.value)


@objectif.command(name="orbe", description="Signaler un orbe de puissance")
@app_commands.describe(rarete="La rareté de l'orbe", zone="La zone (ex. Murdergulch Cross)",
                       timer="Temps restant : 25 (minutes), 1h20, 12:30... (facultatif)",
                       note="Une précision (facultatif)")
@app_commands.choices(rarete=RARETE_CHOIX)
async def o_orbe(inter: discord.Interaction, rarete: app_commands.Choice[str],
                 zone: app_commands.Range[str, 1, 100], timer: str | None = None,
                 note: app_commands.Range[str, 1, 300] | None = None):
    await post_objective(inter, "orbe", zone, timer, note, rarity=rarete.value)


@objectif.command(name="node", description="Signaler un node de ressource")
@app_commands.describe(tier="Le tier du node", zone="La zone (ex. Murdergulch Cross)",
                       ressource="Le type de ressource (facultatif)",
                       timer="Temps restant : 25 (minutes), 1h20, 12:30... (facultatif)",
                       note="Une précision (facultatif)")
@app_commands.choices(tier=TIER_CHOIX, ressource=RESSOURCE_CHOIX)
async def o_node(inter: discord.Interaction, tier: app_commands.Choice[str],
                 zone: app_commands.Range[str, 1, 100],
                 ressource: app_commands.Choice[str] | None = None, timer: str | None = None,
                 note: app_commands.Range[str, 1, 300] | None = None):
    await post_objective(inter, "node", zone, timer, note, tier=tier.value,
                         resource=ressource.value if ressource else None)


@objectif.command(name="liste", description="Voir les objectifs en cours")
async def o_liste(inter: discord.Interaction):
    rows = db.open_objectives(inter.guild_id)
    if not rows:
        await inter.response.send_message("Aucun objectif en cours.", ephemeral=True)
        return
    lines = []
    for o in rows[:25]:
        fin = f"fin <t:{int(o['end_at'])}:R>" if o["end_at"] else "sans timer"
        lines.append(f"**#{o['id']}** {objective_title(o)} — {o['zone']} — {fin}")
    await inter.response.send_message("\n".join(lines)[:2000], ephemeral=True)


@tree.command(name="salon-objectifs", description="Choisir le salon où les objectifs sont signalés (officiers)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(salon="Le salon des objectifs", role="Un rôle à mentionner à chaque objectif (facultatif)")
async def salon_objectifs(inter: discord.Interaction, salon: discord.TextChannel,
                          role: discord.Role | None = None):
    perms = salon.permissions_for(inter.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        await inter.response.send_message(
            f"Je ne peux pas écrire dans {salon.mention} (il me faut Voir le salon, Envoyer des messages "
            "et Intégrer des liens).", ephemeral=True)
        return
    if role and role.is_default():
        role = None
    db.set_obj_config(inter.guild_id, salon.id, role.id if role else None)
    txt = f"✅ Les objectifs seront postés dans {salon.mention}."
    if role:
        txt += f" Le rôle {role.mention} sera mentionné."
        if not role.mentionable and not inter.guild.me.guild_permissions.mention_everyone:
            txt += ("\n⚠️ Ce rôle n'est pas mentionnable : active « Autoriser tout le monde à mentionner "
                    "ce rôle » dans ses paramètres, sinon personne ne sera notifié.")
    txt += ("\nLes joueurs utilisent `/objectif vortex`, `/objectif orbe` ou `/objectif node`.")
    await inter.response.send_message(txt, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


for grp in (gestion, raid, enchere, joueur, roles, objectif):
    tree.add_command(grp)


# ================================================================ démarrage
@client.event
async def setup_hook():
    client.add_dynamic_items(BidButton, RoleButton, ObjButton)
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)  # instantané sur ton serveur
    else:
        await tree.sync()  # partout (peut prendre jusqu'à 1 h la première fois)
    auction_clock.start()
    objective_clock.start()


@client.event
async def on_ready():
    print(f"✅ Connecté en tant que {client.user}. Le bot est prêt !")


@tree.error
async def on_error(inter: discord.Interaction, error: app_commands.AppCommandError):
    msg = "Oups, une erreur est arrivée."
    if isinstance(error, app_commands.MissingPermissions):
        msg = "Cette commande est réservée aux officiers."
    print("Erreur :", repr(error))
    if inter.response.is_done():
        await inter.followup.send(msg, ephemeral=True)
    else:
        await inter.response.send_message(msg, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN or TOKEN == "colle_ton_token_ici":
        raise SystemExit("Il manque le token du bot dans le fichier .env (voir LISEZMOI.md).")
    client.run(TOKEN)
