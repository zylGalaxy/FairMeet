"""Shanghai commercial-center registry and development meal hubs.

The municipal centers are transcribed from the Shanghai Commercial Space
Layout Special Plan (2022-2035), approved by the Shanghai Municipal Government.
Operational metrics remain heuristic until provider adapters refresh them.
"""

from __future__ import annotations

from .models import AreaProfile


PLANNING_SOURCE_URL = (
    "https://www.shanghai.gov.cn/cmsres/a0/a0977a0160e14fdab4679df60e590a1a/"
    "f22573ad09694717ad6db6951e088e82.pdf"
)


def _municipal(
    name: str,
    district: str,
    station: str,
    phase: str,
    cuisines: tuple[str, ...],
    *,
    price_floor: int = 35,
    price_ceiling: int = 300,
    density: float = 0.78,
    shelter: float = 0.82,
    indoor_walk: int = 180,
    aliases: tuple[str, ...] = (),
    backup: str | None = None,
) -> AreaProfile:
    return AreaProfile(
        name=name,
        district=district,
        nearest_station=station,
        price_floor_per_person=price_floor,
        price_ceiling_per_person=price_ceiling,
        restaurant_density=density,
        sheltered_access_score=shelter,
        station_to_indoor_walk_meters=indoor_walk,
        cuisines=cuisines,
        backup_area=backup,
        official_tier="municipal",
        planning_phase=phase,
        planning_source=PLANNING_SOURCE_URL,
        aliases=aliases,
    )


def _meal_hub(
    name: str,
    district: str,
    station: str,
    cuisines: tuple[str, ...],
    *,
    price_floor: int = 35,
    price_ceiling: int = 280,
    density: float = 0.82,
    shelter: float = 0.82,
    indoor_walk: int = 160,
    aliases: tuple[str, ...] = (),
    backup: str | None = None,
) -> AreaProfile:
    return AreaProfile(
        name=name,
        district=district,
        nearest_station=station,
        price_floor_per_person=price_floor,
        price_ceiling_per_person=price_ceiling,
        restaurant_density=density,
        sheltered_access_score=shelter,
        station_to_indoor_walk_meters=indoor_walk,
        cuisines=cuisines,
        backup_area=backup,
        aliases=aliases,
    )


# Complete 29-center baseline: 23 in the main urban area and 6 outside it.
PLANNING_CENTERS: tuple[AreaProfile, ...] = (
    _municipal("小陆家嘴-张杨路", "Pudong", "Lujiazui / Century Avenue", "current", ("chinese", "japanese", "western"), price_floor=75, price_ceiling=420, density=0.90, shelter=0.90, indoor_walk=140, aliases=("Lujiazui", "Century Avenue"), backup="前滩"),
    _municipal("国际旅游度假区", "Pudong", "Disney Resort", "current", ("chinese", "western", "southeast asian"), price_floor=70, price_ceiling=420, density=0.78, shelter=0.75, indoor_walk=260, aliases=("Shanghai International Tourism Resort",), backup="前滩"),
    _municipal("前滩", "Pudong", "Oriental Sports Center", "current", ("chinese", "japanese", "western", "hotpot"), price_floor=55, price_ceiling=360, density=0.88, shelter=0.90, indoor_walk=120, aliases=("Qiantan",), backup="小陆家嘴-张杨路"),
    _municipal("南京东路", "Huangpu", "East Nanjing Road", "current", ("chinese", "japanese", "western", "hotpot"), price_floor=45, price_ceiling=320, density=0.96, shelter=0.86, indoor_walk=150, aliases=("Nanjing East Road",), backup="淮海中路"),
    _municipal("淮海中路", "Huangpu", "South Huangpi Road / Xintiandi", "current", ("chinese", "western", "southeast asian", "japanese"), price_floor=70, price_ceiling=450, density=0.90, shelter=0.78, indoor_walk=220, aliases=("Huaihai Middle Road",), backup="南京东路"),
    _municipal("豫园商城", "Huangpu", "Yuyuan Garden", "current", ("chinese", "hotpot", "southeast asian"), price_floor=45, price_ceiling=280, density=0.86, shelter=0.68, indoor_walk=240, aliases=("Yuyuan",), backup="南京东路"),
    _municipal("南京西路", "Jing'an", "West Nanjing Road", "current", ("chinese", "japanese", "korean", "western"), price_floor=65, price_ceiling=380, density=0.94, shelter=0.92, indoor_walk=120, aliases=("Nanjing West Road",), backup="苏河湾"),
    _municipal("大宁", "Jing'an", "Daning", "current", ("chinese", "hotpot", "japanese", "western"), price_floor=45, price_ceiling=280, density=0.86, shelter=0.88, indoor_walk=140, aliases=("Daning",), backup="南京西路"),
    _municipal("苏河湾", "Jing'an", "North Xizang Road", "long_term", ("chinese", "japanese", "western"), price_floor=55, price_ceiling=340, density=0.76, shelter=0.86, indoor_walk=180, aliases=("Suhe Bay",), backup="南京西路"),
    _municipal("徐家汇", "Xuhui", "Xujiahui", "current", ("chinese", "hotpot", "japanese", "korean"), price_floor=45, price_ceiling=300, density=0.95, shelter=0.94, indoor_walk=90, aliases=("Xujiahui",), backup="徐汇滨江"),
    _municipal("徐汇滨江", "Xuhui", "Yunjin Road / Longyao Road", "long_term", ("chinese", "western", "japanese"), price_floor=65, price_ceiling=380, density=0.72, shelter=0.72, indoor_walk=240, aliases=("Xuhui Riverside",), backup="徐家汇"),
    _municipal("中山公园", "Changning", "Zhongshan Park", "current", ("chinese", "hotpot", "japanese", "korean"), price_floor=40, price_ceiling=260, density=0.92, shelter=0.93, indoor_walk=80, aliases=("Zhongshan Park",), backup="虹桥-古北"),
    _municipal("虹桥-古北", "Changning", "Loushanguan Road / Gubei", "current", ("chinese", "japanese", "korean", "western"), price_floor=55, price_ceiling=340, density=0.82, shelter=0.80, indoor_walk=220, aliases=("Hongqiao-Gubei",), backup="中山公园"),
    _municipal("五角场", "Yangpu", "Wujiaochang", "current", ("chinese", "hotpot", "korean", "barbecue"), price_floor=35, price_ceiling=240, density=0.93, shelter=0.88, indoor_walk=140, aliases=("Wujiaochang",), backup="杨浦滨江"),
    _municipal("杨浦滨江", "Yangpu", "Yangshupu Road", "long_term", ("chinese", "western", "japanese"), price_floor=50, price_ceiling=320, density=0.68, shelter=0.70, indoor_walk=260, aliases=("Yangpu Riverside",), backup="五角场"),
    _municipal("北外滩", "Hongkou", "International Cruise Terminal", "current", ("chinese", "western", "japanese"), price_floor=65, price_ceiling=400, density=0.78, shelter=0.78, indoor_walk=220, aliases=("North Bund",), backup="四川北路"),
    _municipal("四川北路", "Hongkou", "North Sichuan Road", "current", ("chinese", "hotpot", "barbecue"), price_floor=35, price_ceiling=230, density=0.84, shelter=0.76, indoor_walk=220, aliases=("North Sichuan Road",), backup="北外滩"),
    _municipal("真如", "Putuo", "Zhenru", "current", ("chinese", "hotpot", "japanese"), price_floor=40, price_ceiling=260, density=0.78, shelter=0.88, indoor_walk=150, aliases=("Zhenru",), backup="中环（真北）"),
    _municipal("中环（真北）", "Putuo", "Zhenbei / Global Harbor", "current", ("chinese", "hotpot", "japanese", "korean"), price_floor=45, price_ceiling=280, density=0.86, shelter=0.92, indoor_walk=120, aliases=("Zhonghuan Zhenbei", "Zhenbei"), backup="真如"),
    _municipal("吴淞", "Baoshan", "Wusong", "long_term", ("chinese", "seafood", "hotpot"), price_floor=40, price_ceiling=260, density=0.66, shelter=0.72, indoor_walk=220, aliases=("Wusong",), backup="五角场"),
    _municipal("虹桥国际中央商务区", "Minhang", "Hongqiao Railway Station / National Exhibition Center", "current", ("chinese", "hotpot", "western", "japanese"), price_floor=55, price_ceiling=320, density=0.84, shelter=0.92, indoor_walk=100, aliases=("Hongqiao International Central Business District", "Hongqiao Hub"), backup="虹桥-古北"),
    _municipal("吴中路", "Minhang", "Wuzhong Road", "current", ("chinese", "hotpot", "korean", "japanese"), price_floor=45, price_ceiling=280, density=0.84, shelter=0.84, indoor_walk=180, aliases=("Wuzhong Road",), backup="虹桥国际中央商务区"),
    _municipal("莘庄", "Minhang", "Xinzhuang / Qixin Road", "long_term", ("chinese", "hotpot", "japanese"), price_floor=35, price_ceiling=240, density=0.76, shelter=0.86, indoor_walk=140, aliases=("Xinzhuang",), backup="吴中路"),
    _municipal("临港新片区", "Pudong", "Dishui Lake", "current", ("chinese", "seafood", "western"), price_floor=45, price_ceiling=300, density=0.62, shelter=0.72, indoor_walk=240, aliases=("Lingang New Area", "Lingang"), backup="前滩"),
    _municipal("浦东机场-东站", "Pudong", "Pudong Airport / East Station", "long_term", ("chinese", "western", "japanese"), price_floor=55, price_ceiling=340, density=0.62, shelter=0.86, indoor_walk=160, aliases=("Pudong Airport-East Station",), backup="国际旅游度假区"),
    _municipal("嘉定新城", "Jiading", "Jiading Xincheng", "long_term", ("chinese", "hotpot", "japanese"), price_floor=35, price_ceiling=240, density=0.70, shelter=0.84, indoor_walk=150, aliases=("Jiading New City",), backup="真如"),
    _municipal("青浦枢纽", "Qingpu", "Qingpu Railway Station", "long_term", ("chinese", "hotpot", "western"), price_floor=35, price_ceiling=240, density=0.62, shelter=0.82, indoor_walk=150, aliases=("Qingpu Hub",), backup="虹桥国际中央商务区"),
    _municipal("松江枢纽", "Songjiang", "Songjiang South Railway Station", "long_term", ("chinese", "hotpot", "japanese"), price_floor=35, price_ceiling=240, density=0.64, shelter=0.82, indoor_walk=150, aliases=("Songjiang Hub",), backup="嘉定新城"),
    _municipal("奉贤枢纽", "Fengxian", "Fengxian New City", "long_term", ("chinese", "hotpot", "seafood"), price_floor=35, price_ceiling=220, density=0.60, shelter=0.78, indoor_walk=180, aliases=("Fengxian Hub",), backup="莘庄"),
)


# These are practical meal hubs, not additional municipal planning centers.
MEAL_HUBS: tuple[AreaProfile, ...] = (
    _meal_hub("People's Square", "Huangpu", "People's Square", ("chinese", "hotpot", "japanese", "western"), density=0.95, shelter=0.88, indoor_walk=120, aliases=("People's Square",), backup="南京东路"),
    _meal_hub("Xintiandi", "Huangpu", "South Huangpi Road", ("chinese", "western", "southeast asian"), price_floor=90, price_ceiling=450, density=0.82, shelter=0.72, indoor_walk=260, aliases=("新天地",), backup="淮海中路"),
    _meal_hub("Dapuqiao", "Huangpu", "Dapuqiao", ("chinese", "hotpot", "japanese"), density=0.87, shelter=0.89, indoor_walk=90, aliases=("大浦桥",), backup="徐家汇"),
    _meal_hub("Jing'an Temple", "Jing'an", "Jing'an Temple", ("chinese", "hotpot", "japanese", "western"), price_floor=60, price_ceiling=340, density=0.92, shelter=0.90, indoor_walk=110, aliases=("静安寺",), backup="南京西路"),
)


SEED_AREAS: tuple[AreaProfile, ...] = PLANNING_CENTERS + MEAL_HUBS


def _lookup_key(value: str) -> str:
    return value.strip().casefold()


AREA_BY_NAME: dict[str, AreaProfile] = {}
for _area in SEED_AREAS:
    AREA_BY_NAME[_lookup_key(_area.name)] = _area
    for _alias in _area.aliases:
        AREA_BY_NAME[_lookup_key(_alias)] = _area


def get_area(name: str) -> AreaProfile:
    try:
        return AREA_BY_NAME[_lookup_key(name)]
    except KeyError as exc:
        raise KeyError(f"unknown seed area: {name}") from exc

