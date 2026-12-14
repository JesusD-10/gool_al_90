"""Proyección deportiva portable del origen PostgreSQL."""
import hashlib
import sqlite3
from pathlib import Path

COLUMNAS = {
    "api_football_odds": ("public", "fixture_external_id,bookmaker_name,market_name,selection,decimal_odds,received_at".split(",")),
    "competitions": ("football_history", "id,slug,name,country_id,kind".split(",")),
    "countries": ("football_history", "id,name".split(",")),
    "mappings": ("football_history", "entity_type,source_id,external_id,internal_id".split(",")),
    "matches": ("football_history", "id,season_id,home_team_id,away_team_id,match_date,kickoff_utc,date_precision,status,round,group_name,venue_id,neutral_venue,home_score_ft,away_score_ft,home_score_ht,away_score_ht".split(",")),
    "operational_fixtures": ("public", "match_id,match_date,status,venue,round,kickoff_utc,home_score_ft,away_score_ft,home_score_ht,away_score_ht,home_team,away_team,competition,season".split(",")),
    "operational_odds_snapshots": ("public", "canonical_match_id,bookmaker_slug,market_type,observed_at,is_prematch,is_complete,odds_home,odds_draw,odds_away,normalized_home,normalized_draw,normalized_away".split(",")),
    "operational_prediction_snapshots": ("public", "snapshot_id,canonical_match_id,model_id,model_version,origin,recorded_at,generated_at,feature_as_of,kickoff_utc,p_home,p_draw,p_away".split(",")),
    "seasons": ("football_history", "id,competition_id,label".split(",")),
    "sources": ("football_history", "id,slug".split(",")),
    "standings": ("football_history", "season_id,team_id,group_name,snapshot_date,position,played,won,drawn,lost,goals_for,goals_against,goal_difference,points".split(",")),
    "team_aliases": ("football_history", "team_id,alias".split(",")),
    "team_logos": ("football_history", "team_id,url,provider".split(",")),
    "team_match_stats": ("football_history", "match_id,team_id,stats_scope,possession_pct,shots_total,shots_on_target,corners,fouls,yellow_cards,red_cards,xg".split(",")),
    "team_news": ("football_history", "team_id,title,url,published_at,source".split(",")),
    "teams": ("football_history", "id,name,country_id,city,founded_year,venue_id".split(",")),
    "venues": ("football_history", "id,name,city,capacity".split(",")),
}


def firmado(ruta):
    firma = Path(str(ruta) + ".sha256")
    if not ruta.is_file() or not firma.is_file():
        return False
    partes = firma.read_text(encoding="utf-8-sig").split()
    with ruta.open("rb") as f:
        return bool(partes) and hashlib.file_digest(f, "sha256").hexdigest() == partes[0].lower()


class HistoricoSQLite:
    def __init__(self, ruta):
        self.ruta = ruta

    def filas(self, tabla, esquema="public", columnas=None):
        origen, permitidas = COLUMNAS[tabla]
        campos = columnas or permitidas
        if esquema != origen or not set(campos) <= set(permitidas):
            raise ValueError("Proyección histórica desconocida")
        db = sqlite3.connect(self.ruta.resolve().as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            for fila in db.execute(f"SELECT {','.join(campos)} FROM {tabla} ORDER BY rowid"):
                yield dict(fila)
        finally:
            db.close()
