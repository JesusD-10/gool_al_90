"""Competiciones seguidas. Verificado indica mapeo API-Football en el respaldo."""
from typing import NamedTuple


class Competicion(NamedTuple):
    af: int
    fd: int | None
    nombre: str
    pais: str
    tipo: str
    prioridad: int
    verificado: bool
    slug: str


COMPETICIONES = (
    Competicion(281, None, 'Liga 1 Perú', 'Perú', 'league', 1, True, 'per-liga-1'),
    Competicion(78, 2002, 'Bundesliga', 'Alemania', 'league', 2, True, 'ger-bundesliga'),
    Competicion(79, None, '2. Bundesliga', 'Alemania', 'league', 3, False, 'ger-2-bundesliga'),
    Competicion(140, 2014, 'La Liga', 'España', 'league', 1, True, 'esp-la-liga'),
    Competicion(141, None, 'Segunda División de España', 'España', 'league', 3, True, 'esp-segunda'),
    Competicion(94, 2017, 'Primeira Liga', 'Portugal', 'league', 2, True, 'por-primeira-liga'),
    Competicion(95, None, 'Segunda división de Portugal', 'Portugal', 'league', 3, True, 'por-liga-portugal-2'),
    Competicion(39, 2021, 'Premier League', 'Inglaterra', 'league', 1, True, 'eng-premier-league'),
    Competicion(40, 2016, 'Championship', 'Inglaterra', 'league', 2, True, 'eng-championship'),
    Competicion(61, 2015, 'Ligue 1', 'Francia', 'league', 2, True, 'fra-ligue-1'),
    Competicion(135, 2019, 'Serie A', 'Italia', 'league', 2, True, 'ita-serie-a'),
    Competicion(88, 2003, 'Eredivisie', 'Países Bajos', 'league', 2, True, 'ned-eredivisie'),
    Competicion(81, None, 'DFB Pokal', 'Alemania', 'cup', 2, False, 'ger-dfb-pokal'),
    Competicion(143, None, 'Copa del Rey', 'España', 'cup', 2, False, 'esp-copa-del-rey'),
    Competicion(45, None, 'FA Cup', 'Inglaterra', 'cup', 2, True, 'eng-fa-cup'),
    Competicion(66, None, 'Coupe de France', 'Francia', 'cup', 2, False, 'fra-coupe-de-france'),
    Competicion(137, None, 'Coppa Italia', 'Italia', 'cup', 2, False, 'ita-coppa-italia'),
    Competicion(71, 2013, 'Brasileirão Serie A', 'Brasil', 'league', 2, True, 'bra-serie-a'),
    Competicion(128, None, 'Liga Profesional Argentina', 'Argentina', 'league', 2, True, 'arg-primera-division'),
    Competicion(239, None, 'Primera división de Colombia', 'Colombia', 'league', 2, True, 'col-primera-a'),
    Competicion(344, None, 'Primera división de Bolivia', 'Bolivia', 'league', 3, True, 'bol-division-profesional'),
    Competicion(242, None, 'Primera división de Ecuador', 'Ecuador', 'league', 3, True, 'ecu-serie-a'),
    Competicion(262, None, 'Liga MX', 'México', 'league', 2, False, 'mex-liga-mx'),
    Competicion(253, None, 'MLS', 'Estados Unidos', 'league', 2, False, 'usa-mls'),
    Competicion(2, 2001, 'UEFA Champions League', 'Europa', 'cup', 1, True, 'uefa-champions-league'),
    Competicion(3, None, 'UEFA Europa League', 'Europa', 'cup', 1, True, 'uefa-europa-league'),
    Competicion(848, None, 'UEFA Conference League', 'Europa', 'cup', 1, True, 'uefa-conference-league'),
    Competicion(13, 2152, 'Copa Libertadores', 'Internacional', 'cup', 1, True, 'conmebol-libertadores'),
    Competicion(11, None, 'Copa Sudamericana', 'Internacional', 'cup', 1, False, 'conmebol-sudamericana'),
    Competicion(5, None, 'UEFA Nations League', 'Europa', 'league', 3, True, 'uefa-nations-league'),
    Competicion(119, None, 'Superliga de Dinamarca', 'Dinamarca', 'league', 3, True, 'dnk-superliga'),
)
POR_AF = {str(c.af): c for c in COMPETICIONES}
POR_FD = {str(c.fd): c for c in COMPETICIONES if c.fd}
POR_PROVEEDOR = {"api-football": POR_AF, "football-data.org": POR_FD}
# El adaptador local de SportsData AI identifica la Superliga danesa con el ID 271.
# Este mapeo interpreta registros existentes, sin activar consultas a Sportmonks.
POR_PROVEEDOR["sportmonks"] = {"271": POR_AF["119"]}


def ligas_efectivas(actuales):
    return {prov: {**actuales.get(prov, {}), **{k: c.nombre for k, c in indice.items()}}
            for prov, indice in POR_PROVEEDOR.items()}
