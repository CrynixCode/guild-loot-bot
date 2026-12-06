"""Parle à l'API publique d'Albion Online (gratuite, sans clé).

Elle est parfois lente ou en panne : on réessaie quelques fois avant d'abandonner.
"""
import asyncio

import aiohttp

SERVERS = {
    "europe": "https://gameinfo-ams.albiononline.com",
    "americas": "https://gameinfo.albiononline.com",
    "asia": "https://gameinfo-sgp.albiononline.com",
}
SERVER_NAMES = {"europe": "Europe", "americas": "Amériques", "asia": "Asie"}


class AlbionError(Exception):
    pass


async def _get(server, path, params=None):
    url = SERVERS[server] + path
    timeout = aiohttp.ClientTimeout(total=30)
    for attempt in range(3):
        try:
            async with aiohttp.ClientSession(timeout=timeout,
                                             headers={"User-Agent": "guild-loot-bot"}) as s:
                async with s.get(url, params=params) as r:
                    if r.status == 200:
                        return await r.json(content_type=None)
                    if r.status == 404:
                        return None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
        await asyncio.sleep(2 * (attempt + 1))
    raise AlbionError("L'API d'Albion ne répond pas pour l'instant. Réessaie dans quelques minutes.")


async def find_player(server, name):
    """Cherche un personnage par son nom exact (majuscules ignorées)."""
    data = await _get(server, "/api/gameinfo/search", {"q": name})
    for p in (data or {}).get("players", []):
        if p["Name"].lower() == name.lower():
            return p
    return None


async def find_guild(server, name):
    data = await _get(server, "/api/gameinfo/search", {"q": name})
    for g in (data or {}).get("guilds", []):
        if g["Name"].lower() == name.lower():
            return g
    return None


async def guild_members(server, guild_id):
    """Tous les personnages actuellement dans la guilde : {id: nom}."""
    data = await _get(server, f"/api/gameinfo/guilds/{guild_id}/members")
    if data is None:
        raise AlbionError("Guilde introuvable sur l'API d'Albion.")
    return {p["Id"]: p["Name"] for p in data}


async def battle_players(server, battle_id):
    """Les joueurs d'un combat du killboard : {id: {"name", "guildId", ...}}.
    Renvoie None si le combat n'existe pas (ou plus) sur l'API."""
    data = await _get(server, f"/api/gameinfo/battles/{battle_id}")
    if data is None:
        return None
    return data.get("players") or {}


async def confirm_in_guild(server, player, guild_id):
    """Deuxième avis quand la recherche dit « pas dans la guilde ».

    L'API d'Albion n'est pas toujours à jour partout : la recherche, la fiche du joueur et la liste
    des membres de la guilde peuvent dire des choses différentes. On demande aux trois (et on refait
    la recherche une fois) : si l'une d'elles dit que le joueur est dans la guilde, c'est bon.
    """
    pid, name = player["Id"], player["Name"]
    try:
        members = await guild_members(server, guild_id)
        if pid in members:
            return True
    except AlbionError:
        pass
    try:
        detail = await _get(server, f"/api/gameinfo/players/{pid}")
        if detail and detail.get("GuildId") == guild_id:
            return True
    except AlbionError:
        pass
    await asyncio.sleep(2)
    try:
        again = await find_player(server, name)
        if again and again.get("GuildId") == guild_id:
            return True
    except AlbionError:
        pass
    return False
