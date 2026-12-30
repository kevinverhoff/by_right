"""Build an interactive dot-and-flag map of Complete Streets policies in Indiana.

Combines three verified public sources into one self-contained Leaflet map and
searchable directory for byright.kevinverhoff.com:

1. Smart Growth America / National Complete Streets Coalition national policy
   inventory (June 2023 Excel release; their embedded CARTO Policy Atlas is
   currently offline).
2. Indiana Department of Health (IDOH), Division of Nutrition and Physical
   Activity statewide Complete Streets map (January 2019).
3. Direct verification of municipal ordinances, county commissioner resolutions,
   city resolutions, and bi-state MPO policies adopted since 2018 or omitted
   from both trackers.

Design
------
Markers are color-coded by governance level:
- City / Town (green dots): standalone municipal policies.
- County (blue flags): standalone county-level policies (Madison County, 2023;
  Marion County is noted under Indianapolis's consolidated Unigov ordinance).
- Regional MPO (terracotta flags): regional MPO policies governing federal-aid
  projects, including bi-state KIPDA (Clark/Floyd) and OKI (Dearborn).

By default, the map stays uncluttered with dots and flags over subtle county
outlines. Hovering or clicking any marker reveals its official Census/BTS
jurisdiction boundary on demand (and a "Boundaries" toggle shows all of them at
once).

Geographies are fetched from official federal APIs and cached locally in
``indiana_complete_streets_geo.json``:
- US Census Bureau TIGERweb (2020 State, 92 Counties, 28 Incorporated Places,
  including official 2020 Census population ``POP100``).
- USDOT Bureau of Transportation Statistics (NTAD Metropolitan Planning
  Organizations) for all 9 Complete Streets MPOs serving Indiana.

Usage:
    python3 Maps/indiana_complete_streets_map.py
    python3 Maps/indiana_complete_streets_map.py --refresh
    python3 Maps/indiana_complete_streets_map.py --open
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# --- Paths & API endpoints --------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
CACHE_PATH = SCRIPT_DIR / "indiana_complete_streets_geo.json"
DEFAULT_OUT = REPO_ROOT / "indiana_complete_streets_map.html"

USER_AGENT = "by-right-indiana-complete-streets/1.0 (https://byright.kevinverhoff.com)"

TIGER_STATE_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
    "State_County/MapServer/54/query"
)
TIGER_COUNTIES_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
    "State_County/MapServer/55/query"
)
TIGER_PLACES_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
    "Places_CouSub_ConCity_SubMCD/MapServer/25/query"
)
BTS_MPO_URL = (
    "https://services.arcgis.com/xOi1kZaI0eWDREZv/arcgis/rest/services/"
    "NTAD_Metropolitan_Planning_Organizations/FeatureServer/0/query"
)

# Verified source URLs referenced across records and footnotes.
URL_SGA_PAGE = (
    "https://www.smartgrowthamerica.org/program-of-work/complete-streets/"
    "effects-of-complete-street-policy/"
)
URL_SGA_XLSX = (
    "https://wordpress.smartgrowthamerica.org/wp-content/uploads/2024/10/"
    "web-excel-06162023.xlsx"
)
URL_IDOH_PAGE = "https://www.in.gov/health/dnpa/communities"
URL_IDOH_MAP = (
    "https://www.in.gov/dA/44249ba8a8/active-living-tab-3-image-1.jpeg?language_id=1"
)
URL_INDOT_POLICY = (
    "https://www.in.gov/indot/doing-business-with-indot/files/"
    "AM_CompleteStreetsGuideline.pdf"
)
URL_HBD_GUIDEBOOK = (
    "https://healthbydesignonline.org/wp-content/uploads/2023/05/"
    "INTERACTIVE_Active-Living-Guidebook_FINAL_05.24.19.pdf"
)
URL_HBD_SERVICES = "https://healthbydesignonline.org/services"
URL_HBD_2015_SLIDES = (
    "http://indianampo.com/assets/pdfs/"
    "hbd_complete-streets-implementation_2015-mpo-conference_compressed.pdf"
)


# --- Verified policy catalog ------------------------------------------------


@dataclass(frozen=True)
class MunicipalitySpec:
    """Verified municipal Complete Streets policy in Indiana."""

    name: str
    census_basename: str
    county: str
    policy_strength: str  # "ordinance" | "resolution_policy" | "plan"
    policy_type_label: str
    instrument: str
    year: int | None
    updated_year: int | None = None
    sources: tuple[str, ...] = ()
    source_url: str = ""
    notes: str = ""


@dataclass(frozen=True)
class CountySpec:
    """Verified standalone county-level Complete Streets policy in Indiana."""

    name: str
    census_basename: str
    pin_lat: float
    pin_lon: float
    policy_strength: str  # "ordinance" | "resolution_policy" | "plan"
    policy_type_label: str
    instrument: str
    year: int
    updated_year: int | None = None
    sources: tuple[str, ...] = ()
    source_url: str = ""
    notes: str = ""


@dataclass(frozen=True)
class MpoSpec:
    """Verified regional MPO Complete Streets policy serving Indiana."""

    mpo_id: str  # Official USDOT BTS NTAD MPO_ID
    short_name: str
    name: str
    pin_lat: float
    pin_lon: float
    indiana_area: str
    policy_strength: str  # "ordinance" | "resolution_policy" | "plan"
    policy_type_label: str
    instrument: str
    year: int
    updated_year: int | None = None
    bi_state: bool = False
    sources: tuple[str, ...] = ()
    source_url: str = ""
    notes: str = ""


MUNICIPALITIES: tuple[MunicipalitySpec, ...] = (
    MunicipalitySpec(
        name="Anderson",
        census_basename="Anderson",
        county="Madison",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution 13-25 (Complete Streets Guideline & Policy)",
        year=2025,
        sources=("Municipal Record",),
        source_url=(
            "https://citizenportal.ai/articles/6487112/Indiana/Madison-County/"
            "Anderson-City/Anderson-City-council-adopts-Complete-Streets-"
            "guideline-assigns-BPAC-advisory-role"
        ),
        notes=(
            "Adopted by Common Council on Aug. 21, 2025; formalizes an advisory "
            "role for the Bicycle and Pedestrian Advisory Committee."
        ),
    ),
    MunicipalitySpec(
        name="Bedford",
        census_basename="Bedford",
        county="Lawrence",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Complete Streets Ordinance",
        year=2018,
        sources=("IDOH 2019", "Municipal Record"),
        source_url=URL_HBD_GUIDEBOOK,
        notes=(
            "Passed unanimously by City Council on April 10, 2018 following "
            "an Active Living Workshop; profiled in Health by Design's "
            "Indiana Active Living Guidebook."
        ),
    ),
    MunicipalitySpec(
        name="Columbus",
        census_basename="Columbus",
        county="Bartholomew",
        policy_strength="plan",
        policy_type_label="Thoroughfare Plan",
        instrument="2010 Thoroughfare Plan (Complete Streets elements)",
        year=2010,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Integrates Complete Streets design typologies through the city's "
            "adopted Thoroughfare Plan."
        ),
    ),
    MunicipalitySpec(
        name="Culver",
        census_basename="Culver",
        county="Marshall",
        policy_strength="ordinance",
        policy_type_label="Ordinance & Resolution",
        instrument="Resolution 2018-007 & Municipal Code § 151.062",
        year=2018,
        sources=("SGA 2023", "Municipal Record"),
        source_url="https://codelibrary.amlegal.com/codes/culver/latest/culver_in/0-0-0-6031",
        notes=(
            "Codified in Town Code § 151.062; directs staff to use NACTO street "
            "and bikeway guidelines first and foremost and covers privately "
            "constructed streets."
        ),
    ),
    MunicipalitySpec(
        name="Cumberland",
        census_basename="Cumberland",
        county="Hancock / Marion",
        policy_strength="resolution_policy",
        policy_type_label="Policy",
        instrument="Complete Streets Policy",
        year=2020,
        sources=("Municipal Record",),
        source_url=URL_HBD_SERVICES,
        notes=(
            "Adopted in 2020 with policy advising from Health by Design; town "
            "straddles Marion and Hancock counties."
        ),
    ),
    MunicipalitySpec(
        name="Evansville",
        census_basename="Evansville",
        county="Vanderburgh",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Complete Streets Ordinance G-2021-17",
        year=2021,
        sources=("SGA 2023", "Municipal Record"),
        source_url="https://ecode360.com/51361168",
        notes=(
            "Passed Oct. 2021; applies to public, private, and utility projects "
            "with annual public performance reporting and priority for "
            "underserved census tracts."
        ),
    ),
    MunicipalitySpec(
        name="Fort Wayne",
        census_basename="Fort Wayne",
        county="Allen",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution #103-11-2-16-2",
        year=2016,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "City council Complete Streets resolution guiding street planning, "
            "design, and maintenance for all road users."
        ),
    ),
    MunicipalitySpec(
        name="Frankfort",
        census_basename="Frankfort",
        county="Clinton",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution 12-07",
        year=2012,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes="Early small-city Complete Streets resolution in central Indiana.",
    ),
    MunicipalitySpec(
        name="Hammond",
        census_basename="Hammond",
        county="Lake",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution No. 18R-48",
        year=2018,
        sources=("Municipal Record",),
        notes=(
            "Passed unanimously by Common Council on Dec. 17, 2018, designating "
            "Hammond a Complete Streets community; followed by a 2024 Vision "
            "Zero resolution."
        ),
    ),
    MunicipalitySpec(
        name="Huntingburg",
        census_basename="Huntingburg",
        county="Dubois",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Complete Streets Resolution",
        year=2018,
        sources=("IDOH 2019", "Municipal Record"),
        source_url=URL_IDOH_PAGE,
        notes=(
            "Brought before the Board of Public Works in April 2018 and mapped "
            "on IDOH's Jan. 2019 Complete Streets map; later paired with a "
            "March 2026 Safe Streets / Complete Streets council resolution."
        ),
    ),
    MunicipalitySpec(
        name="Indianapolis (Marion Co.)",
        census_basename="Indianapolis city (balance)",
        county="Marion",
        policy_strength="ordinance",
        policy_type_label="City-County Ordinance",
        instrument="Municipal Code Ch. 431, Art. VIII (Updated 2022)",
        year=2012,
        updated_year=2022,
        sources=("SGA 2023", "IDOH 2019", "Municipal Record"),
        source_url="https://www.indy.gov/activity/complete-streets-policy",
        notes=(
            "Consolidated city-county (Unigov) ordinance named Best Complete "
            "Streets Policy in the U.S. for 2012 by Smart Growth America. "
            "Strengthened in June 2022 with a Complete Streets Checklist, "
            "public exception reporting, and a Fatal Crash Review Team."
        ),
    ),
    MunicipalitySpec(
        name="Kokomo",
        census_basename="Kokomo",
        county="Howard",
        policy_strength="resolution_policy",
        policy_type_label="Policy",
        instrument="Complete Streets Policy",
        year=2017,
        sources=("SGA 2023",),
        source_url=URL_SGA_PAGE,
        notes="Adopted via Board of Public Works and Safety in 2017.",
    ),
    MunicipalitySpec(
        name="La Crosse",
        census_basename="La Crosse",
        county="LaPorte",
        policy_strength="ordinance",
        policy_type_label="Ordinance & Plan",
        instrument="Ordinance No. 2016-08-02 & 2016 Complete Streets Plan",
        year=2016,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "One of the smallest municipalities in the country (pop. 555) to "
            "adopt a binding Complete Streets ordinance alongside a plan."
        ),
    ),
    MunicipalitySpec(
        name="La Porte",
        census_basename="La Porte",
        county="LaPorte",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Ordinance 13-2015",
        year=2015,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes="Binding municipal Complete Streets ordinance in Northwest Indiana.",
    ),
    MunicipalitySpec(
        name="Lafayette",
        census_basename="Lafayette",
        county="Tippecanoe",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution 2017-07",
        year=2017,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Standalone city resolution complementing the Tippecanoe County "
            "Area Plan Commission's regional policy."
        ),
    ),
    MunicipalitySpec(
        name="Logansport",
        census_basename="Logansport",
        county="Cass",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Ordinance No. 2014-51",
        year=2014,
        sources=("IDOH 2019", "Municipal Record"),
        source_url=URL_IDOH_PAGE,
        notes=(
            "Binding Complete Streets ordinance passed by the Logansport Common "
            "Council; mapped on IDOH's 2019 map but omitted from SGA's 2023 table."
        ),
    ),
    MunicipalitySpec(
        name="Lowell",
        census_basename="Lowell",
        county="Lake",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Complete Streets Ordinance",
        year=2014,
        sources=("IDOH 2019", "Municipal Record"),
        source_url=URL_HBD_2015_SLIDES,
        notes=(
            "Adopted in 2014 per Health by Design's Indiana MPO Conference "
            "tracker and included on IDOH's Jan. 2019 map."
        ),
    ),
    MunicipalitySpec(
        name="North Salem",
        census_basename="North Salem",
        county="Hendricks",
        policy_strength="resolution_policy",
        policy_type_label="Policy (IDOH Map)",
        instrument="Listed on IDOH Jan. 2019 Complete Streets Map",
        year=None,
        sources=("IDOH 2019",),
        source_url=URL_IDOH_MAP,
        notes=(
            "Mapped as an existing Complete Streets community on IDOH's Jan. "
            "2019 statewide map; standalone ordinance or resolution text and "
            "adoption year are not indexed online."
        ),
    ),
    MunicipalitySpec(
        name="Peru",
        census_basename="Peru",
        county="Miami",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Ordinance 31, 2013",
        year=2013,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Scored 92.8/100 and ranked #2 in the nation in Smart Growth "
            "America's Best Complete Streets Policies of 2013 report."
        ),
    ),
    MunicipalitySpec(
        name="Plymouth",
        census_basename="Plymouth",
        county="Marshall",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution No. 2018-833",
        year=2018,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes="Passed by the Common Council and Board of Public Works in 2018.",
    ),
    MunicipalitySpec(
        name="Richmond",
        census_basename="Richmond",
        county="Wayne",
        policy_strength="plan",
        policy_type_label="Transportation Plan",
        instrument="2011 Richmond Transportation Plan",
        year=2011,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Adopted Complete Streets design policy through the 2011 "
            "Transportation Plan."
        ),
    ),
    MunicipalitySpec(
        name="South Bend",
        census_basename="South Bend",
        county="St. Joseph",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution 69-2015",
        year=2015,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "City resolution later reinforced by MACOG's 2019 regional "
            "Complete Streets policy."
        ),
    ),
    MunicipalitySpec(
        name="Union City",
        census_basename="Union City",
        county="Randolph",
        policy_strength="resolution_policy",
        policy_type_label="Resolution",
        instrument="Resolution No. 2017-R-16",
        year=2017,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes="Small-town Complete Streets resolution on the Indiana–Ohio border.",
    ),
    MunicipalitySpec(
        name="Vincennes",
        census_basename="Vincennes",
        county="Knox",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Complete Streets Ordinance 31-2015",
        year=2015,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes="Binding municipal Complete Streets ordinance in southwest Indiana.",
    ),
    MunicipalitySpec(
        name="Warsaw",
        census_basename="Warsaw",
        county="Kosciusko",
        policy_strength="resolution_policy",
        policy_type_label="Resolution & Policy",
        instrument="Resolution #2021-03-02",
        year=2021,
        sources=("Municipal Record",),
        notes=(
            "Approved in March 2021 by Warsaw city leadership and Board of "
            "Public Works and Safety."
        ),
    ),
    MunicipalitySpec(
        name="Westfield",
        census_basename="Westfield",
        county="Hamilton",
        policy_strength="resolution_policy",
        policy_type_label="Policy / Resolution",
        instrument="Resolution 12-114",
        year=2013,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Promotes an interdisciplinary approach by developers, planners, "
            "and engineers in street design."
        ),
    ),
    MunicipalitySpec(
        name="Whitestown",
        census_basename="Whitestown",
        county="Boone",
        policy_strength="resolution_policy",
        policy_type_label="Policy",
        instrument="Complete Streets Policy",
        year=2014,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Adopted by the Town of Whitestown to support multimodal travel "
            "along public rights-of-way."
        ),
    ),
    MunicipalitySpec(
        name="Winfield",
        census_basename="Winfield",
        county="Lake",
        policy_strength="ordinance",
        policy_type_label="Ordinance",
        instrument="Ordinance 296 (Municipal Code § 150.35)",
        year=2019,
        sources=("Municipal Record",),
        source_url="https://codelibrary.amlegal.com/codes/winfieldin/latest/winfield_in/0-0-0-1908",
        notes=(
            "Adopted in 2019 following Plan Commission recommendation; directs "
            "staff and consultants to apply the Complete Streets Program & Policy "
            "to public streets and sidewalks."
        ),
    ),
)

COUNTIES: tuple[CountySpec, ...] = (
    CountySpec(
        name="Madison County",
        census_basename="Madison",
        # Offset slightly north of Anderson so Anderson (city), Madison County
        # (county), and MCCOG (MPO) remain individually clickable at state zoom.
        pin_lat=40.235,
        pin_lon=-85.720,
        policy_strength="resolution_policy",
        policy_type_label="Commissioners Resolution",
        instrument="Board of Commissioners Complete Streets Policy (July 5, 2023)",
        year=2023,
        sources=("Municipal Record",),
        notes=(
            "Adopted July 5, 2023 by the Madison County Board of Commissioners, "
            "mandating Complete Streets consideration in project decisions across "
            "unincorporated Madison County. (Marion County is also covered via "
            "Indianapolis's consolidated Unigov ordinance.)"
        ),
    ),
)

MPOS: tuple[MpoSpec, ...] = (
    MpoSpec(
        mpo_id="18198201",
        short_name="Bloomington/Monroe County MPO",
        name="Bloomington/Monroe County Metropolitan Planning Organization (BMCMPO)",
        pin_lat=39.1653,
        pin_lon=-86.5264,
        indiana_area="Monroe County (Bloomington, Ellettsville urbanized area)",
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="BMCMPO Complete Streets Policy",
        year=2009,
        updated_year=2018,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=(
            "https://bloomington.in.gov/sites/default/files/2026-06/"
            "BMCMPO%20Complete%20Streets%20Policy%20-%20FINAL%20-%20ADOPTED%2011-09-18.pdf"
        ),
        notes=(
            "Indiana's first Complete Streets policy (2009), substantially "
            "updated in Nov. 2018 with equity metrics and formal exception appeals."
        ),
    ),
    MpoSpec(
        mpo_id="18198600",
        short_name="Evansville MPO",
        name="Evansville Metropolitan Planning Organization (EMPO)",
        # Slightly east of Evansville city dot into Warrick Co. portion of MPO
        pin_lat=38.030,
        pin_lon=-87.345,
        indiana_area="Vanderburgh & Warrick counties, IN (plus Henderson Co., KY)",
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="Complete Streets Policy",
        year=2012,
        bi_state=True,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Bi-state MPO policy covering federally funded projects in "
            "Vanderburgh and Warrick counties, IN and Henderson County, KY."
        ),
    ),
    MpoSpec(
        mpo_id="18197800",
        short_name="Indianapolis MPO (IMPO)",
        name="Indianapolis Metropolitan Planning Organization (IMPO)",
        # Offset NE of Indianapolis dot into central IMPO metro core
        pin_lat=39.915,
        pin_lon=-86.015,
        indiana_area=(
            "Marion Co. & urbanized parts of Boone, Hamilton, Hancock, "
            "Hendricks, Johnson, Morgan & Shelby counties"
        ),
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="Regional Complete Streets Policy",
        year=2014,
        updated_year=2024,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Applies to IMPO-managed federal STBG and TAP funds across Central "
            "Indiana member cities and towns (including Carmel, Fishers, "
            "Noblesville, Greenwood, Brownsburg, Plainfield, Zionsville, etc.)."
        ),
    ),
    MpoSpec(
        mpo_id="21197300",
        short_name="KIPDA (Louisville / Southern IN)",
        name="Kentuckiana Regional Planning & Development Agency (KIPDA)",
        pin_lat=38.295,
        pin_lon=-85.755,
        indiana_area="Clark & Floyd counties, IN (plus Louisville metro, KY)",
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="KIPDA Complete Streets Policy",
        year=2022,
        bi_state=True,
        sources=("Municipal Record",),
        notes=(
            "Bi-state MPO policy approved Aug. 25, 2022; requires bike, "
            "pedestrian, or transit accommodations on MPO-funded projects in "
            "Clark and Floyd counties (New Albany, Jeffersonville, Clarksville)."
        ),
    ),
    MpoSpec(
        mpo_id="18196900",
        short_name="Madison County COG (MCCOG)",
        name="Madison County Council of Governments (MCCOG)",
        # Slightly south of Anderson (Pendleton area) to avoid pin overlap
        pin_lat=40.005,
        pin_lon=-85.745,
        indiana_area="Madison County (Anderson, Pendleton, Elwood, Alexandria)",
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="Complete Streets Policy",
        year=2010,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes="Second regional Complete Streets policy adopted in Indiana (2010).",
    ),
    MpoSpec(
        mpo_id="18197401",
        short_name="Michiana Area COG (MACOG)",
        name="Michiana Area Council of Governments (MACOG)",
        # Centered between South Bend/Mishawaka and Elkhart
        pin_lat=41.685,
        pin_lon=-86.005,
        indiana_area="St. Joseph & Elkhart counties (federal MPO; also RPO for Marshall & Kosciusko)",
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="Regional Complete Streets Policy",
        year=2019,
        sources=("SGA 2023",),
        source_url=URL_SGA_PAGE,
        notes=(
            "Adopted July 2019; federal MPO boundary covers South Bend, "
            "Mishawaka, Elkhart, and Goshen (MACOG also serves Marshall and "
            "Kosciusko counties as a regional planning organization)."
        ),
    ),
    MpoSpec(
        mpo_id="18197501",
        short_name="NIRPC (Northwest Indiana)",
        name="Northwestern Indiana Regional Planning Commission (NIRPC)",
        # NIRPC headquarters in Portage, Porter County
        pin_lat=41.576,
        pin_lon=-87.176,
        indiana_area="Lake, Porter & LaPorte counties",
        policy_strength="resolution_policy",
        policy_type_label="MPO Resolution & Guidelines",
        instrument="Resolution 10-05 & Complete / Living Streets Policy",
        year=2010,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Regional Complete Streets / Living Streets policy covering Gary, "
            "Hammond, Valparaiso, Michigan City, Crown Point, and surrounding "
            "Lake, Porter, and LaPorte communities."
        ),
    ),
    MpoSpec(
        mpo_id="39197400",
        short_name="OKI (Cincinnati / Dearborn Co.)",
        name="Ohio-Kentucky-Indiana Regional Council of Governments (OKI)",
        pin_lat=39.092,
        pin_lon=-84.855,
        indiana_area="Dearborn County, IN (plus SW Ohio & Northern KY)",
        policy_strength="resolution_policy",
        policy_type_label="MPO Policy",
        instrument="OKI Regional Complete Streets Policy",
        year=2022,
        bi_state=True,
        sources=("Municipal Record",),
        notes=(
            "Tri-state MPO policy adopted Nov. 2022; requires project sponsors "
            "seeking OKI federal funds in Dearborn County (Lawrenceburg, "
            "Aurora, Greendale) to evaluate Complete Streets treatments."
        ),
    ),
    MpoSpec(
        mpo_id="18197601",
        short_name="Tippecanoe County APC",
        name="Area Plan Commission of Tippecanoe County (APCTC)",
        # Slightly NW of Lafayette dot (West Lafayette / Tippecanoe hub)
        pin_lat=40.475,
        pin_lon=-86.945,
        indiana_area="Tippecanoe County (Lafayette & West Lafayette)",
        policy_strength="plan",
        policy_type_label="MPO Transportation Plan",
        instrument="MTP 2040: Completing Our Streets",
        year=2012,
        sources=("SGA 2023", "IDOH 2019"),
        source_url=URL_SGA_PAGE,
        notes=(
            "Regional Complete Streets framework governing federally funded "
            "transportation projects across Lafayette, West Lafayette, and "
            "Tippecanoe County."
        ),
    ),
)


# --- Geometry fetch & caching -----------------------------------------------


def fetch_json(url: str, params: dict[str, Any], tries: int = 3) -> dict[str, Any]:
    """GET a JSON/GeoJSON ArcGIS REST response with simple retry."""
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    for attempt in range(tries):
        try:
            req = urllib.request.Request(full_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if "error" in data:
                raise RuntimeError(f"ArcGIS error from {url}: {data['error']}")
            return data
        except Exception as exc:
            if attempt == tries - 1:
                raise RuntimeError(f"Failed fetching {url}: {exc}") from exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Unreachable retry loop for {url}")


def fetch_all_geometries() -> dict[str, Any]:
    """Download state, county, municipal place, and MPO GeoJSON layers."""
    print("Fetching Indiana state boundary (Census TIGERweb 2020)...")
    state_fc = fetch_json(
        TIGER_STATE_URL,
        {
            "where": "STATE='18'",
            "outFields": "NAME,GEOID,POP100",
            "outSR": "4326",
            "maxAllowableOffset": "0.004",
            "geometryPrecision": "4",
            "f": "geojson",
        },
    )
    if len(state_fc.get("features", [])) != 1:
        raise RuntimeError(f"Expected 1 state feature, got {len(state_fc.get('features', []))}")

    print("Fetching 92 Indiana county boundaries (Census TIGERweb 2020)...")
    counties_fc = fetch_json(
        TIGER_COUNTIES_URL,
        {
            "where": "STATE='18'",
            "outFields": "BASENAME,GEOID,POP100",
            "outSR": "4326",
            "maxAllowableOffset": "0.004",
            "geometryPrecision": "4",
            "f": "geojson",
        },
    )
    if len(counties_fc.get("features", [])) != 92:
        raise RuntimeError(
            f"Expected 92 Indiana counties, got {len(counties_fc.get('features', []))}"
        )

    print(f"Fetching {len(MUNICIPALITIES)} municipal boundaries (Census TIGERweb 2020)...")
    names_sql = ",".join(f"'{m.census_basename}'" for m in MUNICIPALITIES)
    places_fc = fetch_json(
        TIGER_PLACES_URL,
        {
            "where": f"STATE='18' AND BASENAME IN ({names_sql})",
            "outFields": "BASENAME,NAME,GEOID,CENTLAT,CENTLON,POP100",
            "outSR": "4326",
            "maxAllowableOffset": "0.0005",
            "geometryPrecision": "4",
            "f": "geojson",
        },
    )
    found_places = {
        f["properties"]["BASENAME"]: f for f in places_fc.get("features", [])
    }
    missing_places = [
        m.census_basename for m in MUNICIPALITIES if m.census_basename not in found_places
    ]
    if missing_places:
        raise RuntimeError(f"Missing places from Census TIGERweb: {missing_places}")

    print(f"Fetching {len(MPOS)} regional MPO boundaries (USDOT BTS NTAD)...")
    mpo_sql = ",".join(f"'{m.mpo_id}'" for m in MPOS)
    mpos_fc = fetch_json(
        BTS_MPO_URL,
        {
            "where": f"MPO_ID IN ({mpo_sql})",
            "outFields": "MPO_ID,MPO_NAME,STATE",
            "outSR": "4326",
            "maxAllowableOffset": "0.003",
            "geometryPrecision": "4",
            "f": "geojson",
        },
    )
    found_mpos = {f["properties"]["MPO_ID"]: f for f in mpos_fc.get("features", [])}
    missing_mpos = [m.mpo_id for m in MPOS if m.mpo_id not in found_mpos]
    if missing_mpos:
        raise RuntimeError(f"Missing MPOs from BTS NTAD: {missing_mpos}")

    return {
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "state": state_fc,
        "counties": counties_fc,
        "places": places_fc,
        "mpos": mpos_fc,
    }


def load_or_fetch_geometries(refresh: bool = False) -> dict[str, Any]:
    """Load cached GeoJSON bundle or fetch fresh from Census/BTS APIs."""
    if refresh or not CACHE_PATH.exists():
        bundle = fetch_all_geometries()
        CACHE_PATH.write_text(json.dumps(bundle, separators=(",", ":")), encoding="utf-8")
        print(f"Cached federal geometries -> {CACHE_PATH} ({CACHE_PATH.stat().st_size:,} bytes)")
        return bundle

    bundle = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    print(f"Using cached geometries from {CACHE_PATH.name} (fetched {bundle.get('fetched_at', 'unknown')}).")
    return bundle


# --- Spatial helpers (pure stdlib point-in-polygon) -------------------------


def _in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / (yj - yi) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_in_geojson_geom(lon: float, lat: float, geom: dict[str, Any]) -> bool:
    """Return True if (lon, lat) lies inside a GeoJSON Polygon or MultiPolygon."""
    gtype = geom["type"]
    polys = [geom["coordinates"]] if gtype == "Polygon" else geom["coordinates"]
    for rings in polys:
        if not rings:
            continue
        if _in_ring(lon, lat, rings[0]):
            if not any(_in_ring(lon, lat, hole) for hole in rings[1:]):
                return True
    return False


def build_payload(bundle: dict[str, Any]) -> dict[str, Any]:
    """Build a unified pin + on-demand boundary payload across cities, counties, and MPOs."""
    state_feat = bundle["state"]["features"][0]
    indiana_pop = int(state_feat["properties"]["POP100"])

    places_by_base = {
        f["properties"]["BASENAME"]: f for f in bundle["places"]["features"]
    }
    counties_by_base = {
        f["properties"]["BASENAME"]: f for f in bundle["counties"]["features"]
    }
    mpos_by_id = {f["properties"]["MPO_ID"]: f for f in bundle["mpos"]["features"]}

    entries: list[dict[str, Any]] = []
    boundaries: dict[str, dict[str, Any]] = {}

    # 1. Regional MPOs (keep geometries handy for point-in-polygon derivation)
    mpo_geom_pairs: list[tuple[str, dict[str, Any]]] = []
    for spec in MPOS:
        feat = mpos_by_id[spec.mpo_id]
        eid = f"mpo:{spec.mpo_id}"
        mpo_geom_pairs.append((spec.short_name, feat["geometry"]))
        boundaries[eid] = {
            "type": "Feature",
            "properties": {"id": eid, "level": "mpo", "name": spec.short_name},
            "geometry": feat["geometry"],
        }
        entries.append(
            {
                "id": eid,
                "level": "mpo",
                "name": spec.short_name,
                "full_name": spec.name,
                "subtitle": spec.indiana_area,
                "lat": spec.pin_lat,
                "lon": spec.pin_lon,
                "pop": None,
                "policy_strength": spec.policy_strength,
                "policy_type_label": spec.policy_type_label,
                "instrument": spec.instrument,
                "year": spec.year,
                "updated_year": spec.updated_year,
                "bi_state": spec.bi_state,
                "mpo_umbrella": None,
                "mapped_cities": [],
                "sources": list(spec.sources),
                "source_url": spec.source_url,
                "notes": spec.notes,
            }
        )

    # 2. Standalone Counties
    for spec in COUNTIES:
        feat = counties_by_base[spec.census_basename]
        cprops = feat["properties"]
        eid = f"county:{cprops['GEOID']}"
        boundaries[eid] = {
            "type": "Feature",
            "properties": {"id": eid, "level": "county", "name": spec.name},
            "geometry": feat["geometry"],
        }
        entries.append(
            {
                "id": eid,
                "level": "county",
                "name": spec.name,
                "full_name": f"{spec.name}, Indiana",
                "subtitle": "Unincorporated county roads & project decisions",
                "lat": spec.pin_lat,
                "lon": spec.pin_lon,
                "pop": int(cprops["POP100"]),
                "policy_strength": spec.policy_strength,
                "policy_type_label": spec.policy_type_label,
                "instrument": spec.instrument,
                "year": spec.year,
                "updated_year": spec.updated_year,
                "bi_state": False,
                "mpo_umbrella": "Madison County COG (MCCOG)" if spec.census_basename == "Madison" else None,
                "mapped_cities": [],
                "sources": list(spec.sources),
                "source_url": spec.source_url,
                "notes": spec.notes,
            }
        )

    # 3. Cities & Towns (derive MPO umbrella mathematically from BTS polygons)
    mpo_members: dict[str, list[str]] = {name: [] for name, _ in mpo_geom_pairs}
    for spec in MUNICIPALITIES:
        feat = places_by_base[spec.census_basename]
        cprops = feat["properties"]
        lat = round(float(cprops["CENTLAT"]), 5)
        lon = round(float(cprops["CENTLON"]), 5)
        pop = int(cprops["POP100"])
        eid = f"city:{cprops['GEOID']}"

        covering = [
            mname
            for mname, geom in mpo_geom_pairs
            if point_in_geojson_geom(lon, lat, geom)
        ]
        for mname in covering:
            mpo_members[mname].append(spec.name)

        boundaries[eid] = {
            "type": "Feature",
            "properties": {"id": eid, "level": "city", "name": spec.name},
            "geometry": feat["geometry"],
        }
        entries.append(
            {
                "id": eid,
                "level": "city",
                "name": spec.name,
                "full_name": cprops["NAME"],
                "subtitle": f"{spec.county} County",
                "lat": lat,
                "lon": lon,
                "pop": pop,
                "policy_strength": spec.policy_strength,
                "policy_type_label": spec.policy_type_label,
                "instrument": spec.instrument,
                "year": spec.year,
                "updated_year": spec.updated_year,
                "bi_state": False,
                "mpo_umbrella": covering[0] if covering else None,
                "mapped_cities": [],
                "sources": list(spec.sources),
                "source_url": spec.source_url,
                "notes": spec.notes,
            }
        )

    # Attach member city lists back onto MPO entries
    for entry in entries:
        if entry["level"] == "mpo":
            entry["mapped_cities"] = sorted(mpo_members.get(entry["name"], []))

    # Slim 92-county background outlines
    county_outlines = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": f["properties"]["BASENAME"]},
                "geometry": f["geometry"],
            }
            for f in bundle["counties"]["features"]
        ],
    }

    return {
        "meta": {
            "indiana_pop_2020": indiana_pop,
            "fetched_at": bundle.get("fetched_at", ""),
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "city_count": len(MUNICIPALITIES),
            "county_count": len(COUNTIES),
            "mpo_count": len(MPOS),
            "total_count": len(entries),
            "indot_url": URL_INDOT_POLICY,
            "sga_url": URL_SGA_PAGE,
            "sga_xlsx_url": URL_SGA_XLSX,
            "idoh_url": URL_IDOH_PAGE,
            "idoh_map_url": URL_IDOH_MAP,
        },
        "state": state_feat,
        "counties": county_outlines,
        "entries": entries,
        "boundaries": boundaries,
    }


# --- HTML Template ----------------------------------------------------------

HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Complete Streets Policies in Indiana — By Right</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Serif:wght@500;600&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
      integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
        integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
<style>
  :root {
    color-scheme: light;
    --page: #f5f1e8;
    --surface: #fcfaf4;
    --surface-2: #f1ebdd;
    --ink: #1e241b;
    --ink-soft: #4e5647;
    --muted: #787e70;
    --rule: #ddd4c0;
    --border: rgba(30, 36, 27, 0.13);
    --row-hover: rgba(166, 67, 31, 0.06);
    --row-active: rgba(47, 107, 72, 0.10);

    /* Governance-level colors: City / County / MPO */
    --c-city: #2f6b48;
    --c-city-bg: rgba(47, 107, 72, 0.13);
    --c-county: #2563a6;
    --c-county-bg: rgba(37, 99, 166, 0.13);
    --c-mpo: #b84a1e;
    --c-mpo-bg: rgba(184, 74, 30, 0.13);

    --c-state: #2c3327;
    --c-county-line: #9a9483;
    --accent: #a6431f;
  }

  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      color-scheme: dark;
      --page: #111311;
      --surface: #191c18;
      --surface-2: #222621;
      --ink: #f2efe7;
      --ink-soft: #c4c0b4;
      --muted: #8c8c82;
      --rule: #2e332c;
      --border: rgba(242, 239, 231, 0.12);
      --row-hover: rgba(235, 124, 73, 0.09);
      --row-active: rgba(68, 179, 114, 0.16);

      --c-city: #44b372;
      --c-city-bg: rgba(68, 179, 114, 0.18);
      --c-county: #5c9ee0;
      --c-county-bg: rgba(92, 158, 224, 0.18);
      --c-mpo: #eb7c49;
      --c-mpo-bg: rgba(235, 124, 73, 0.18);

      --c-state: #d8d3c6;
      --c-county-line: #5b5f55;
      --accent: #eb7c49;
    }
  }

  :root[data-theme="dark"] {
    color-scheme: dark;
    --page: #111311;
    --surface: #191c18;
    --surface-2: #222621;
    --ink: #f2efe7;
    --ink-soft: #c4c0b4;
    --muted: #8c8c82;
    --rule: #2e332c;
    --border: rgba(242, 239, 231, 0.12);
    --row-hover: rgba(235, 124, 73, 0.09);
    --row-active: rgba(68, 179, 114, 0.16);

    --c-city: #44b372;
    --c-city-bg: rgba(68, 179, 114, 0.18);
    --c-county: #5c9ee0;
    --c-county-bg: rgba(92, 158, 224, 0.18);
    --c-mpo: #eb7c49;
    --c-mpo-bg: rgba(235, 124, 73, 0.18);

    --c-state: #d8d3c6;
    --c-county-line: #5b5f55;
    --accent: #eb7c49;
  }

  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; }
  body {
    background: var(--page);
    color: var(--ink);
    font: 14.5px/1.5 'IBM Plex Sans', system-ui, -apple-system, sans-serif;
    -webkit-font-smoothing: antialiased;
  }

  .wrap {
    max-width: 1260px;
    margin: 0 auto;
    padding: 24px 18px 56px;
  }

  /* Header */
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 10px;
    font-family: 'IBM Plex Mono', monospace;
    font-size: 12px;
    color: var(--muted);
  }
  .back {
    color: var(--accent);
    text-decoration: none;
    font-weight: 500;
  }
  .back:hover { text-decoration: underline; }

  h1 {
    font-family: 'IBM Plex Serif', Georgia, serif;
    font-size: 29px;
    line-height: 1.18;
    font-weight: 600;
    letter-spacing: -0.015em;
    margin: 0 0 8px;
  }
  .sub {
    color: var(--ink-soft);
    font-size: 14.5px;
    margin: 0 0 18px;
    max-width: 78ch;
    line-height: 1.55;
  }

  /* Panels & KPI row */
  .panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
  }
  .kpis {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
    padding: 14px 18px;
    margin-bottom: 14px;
  }
  @media (max-width: 780px) {
    .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .kpi .k {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10.5px;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 3px;
  }
  .kpi .v {
    font-size: 24px;
    font-weight: 600;
    letter-spacing: -0.02em;
    line-height: 1.12;
    font-variant-numeric: tabular-nums;
  }
  .kpi .n {
    font-size: 12px;
    color: var(--ink-soft);
    margin-top: 3px;
    line-height: 1.35;
  }

  /* Controls */
  .controls {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-bottom: 14px;
  }
  .seg {
    display: inline-flex;
    flex-wrap: wrap;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 3px;
    gap: 2px;
  }
  .seg button {
    appearance: none;
    border: 0;
    background: transparent;
    cursor: pointer;
    font: inherit;
    font-size: 13px;
    color: var(--ink-soft);
    padding: 6px 11px;
    border-radius: 6px;
    white-space: nowrap;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .seg button:hover { background: var(--row-hover); color: var(--ink); }
  .seg button[aria-pressed="true"] {
    background: var(--ink);
    color: var(--surface);
    font-weight: 600;
  }
  .seg .sw-dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    display: inline-block;
    flex: 0 0 auto;
  }
  .seg .sw-flag {
    width: 11px;
    height: 12px;
    display: inline-block;
    flex: 0 0 auto;
  }
  .sel {
    appearance: none;
    font: inherit;
    font-size: 13px;
    color: var(--ink);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 10px;
    cursor: pointer;
  }
  .spacer { flex: 1 1 auto; }
  .toggle-row {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .chip-btn {
    appearance: none;
    cursor: pointer;
    font: inherit;
    font-size: 12.5px;
    color: var(--ink-soft);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 11px;
    white-space: nowrap;
  }
  .chip-btn:hover { color: var(--ink); border-color: var(--muted); }
  .chip-btn[aria-pressed="true"] {
    background: var(--surface-2);
    color: var(--ink);
    border-color: var(--ink-soft);
    font-weight: 500;
  }

  /* Main 2-column layout */
  .cols {
    display: grid;
    grid-template-columns: minmax(340px, 1.18fr) minmax(340px, 0.92fr);
    gap: 14px;
    align-items: start;
  }
  @media (max-width: 920px) {
    .cols { grid-template-columns: 1fr; }
  }

  .mapcard {
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }
  #map {
    width: 100%;
    height: 660px;
    background: var(--surface-2);
  }
  @media (max-width: 920px) {
    #map { height: 500px; }
  }
  .legendbar {
    display: flex;
    flex-wrap: wrap;
    gap: 10px 20px;
    align-items: center;
    padding: 10px 14px;
    border-top: 1px solid var(--rule);
    font-size: 12px;
    color: var(--ink-soft);
  }
  .leg-item { display: inline-flex; align-items: center; gap: 6px; }
  .leg-dot {
    width: 11px; height: 11px; border-radius: 50%;
    background: var(--c-city);
    border: 2px solid var(--surface);
    box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.28);
  }
  .leg-hint {
    margin-left: auto;
    font-size: 11.5px;
    color: var(--muted);
  }
  @media (max-width: 640px) {
    .leg-hint { margin-left: 0; }
  }

  /* Sidebar Directory */
  .sidecard {
    display: flex;
    flex-direction: column;
    overflow: hidden;
    max-height: 706px;
  }
  @media (max-width: 920px) {
    .sidecard { max-height: none; }
  }
  .sidehead {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
    padding: 12px 14px 8px;
    border-bottom: 1px solid var(--rule);
  }
  .sidehead h2 {
    font-family: 'IBM Plex Serif', Georgia, serif;
    font-size: 16px;
    font-weight: 600;
    margin: 0;
  }
  .sidehead span {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11.5px;
    color: var(--muted);
  }

  .listbar {
    display: flex;
    gap: 8px;
    padding: 10px 12px;
    border-bottom: 1px solid var(--rule);
    background: var(--surface-2);
  }
  .search {
    flex: 1;
    min-width: 0;
    font: inherit;
    font-size: 13px;
    padding: 6px 10px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--ink);
  }
  .search:focus { outline: 2px solid var(--accent); outline-offset: -1px; }
  .sort {
    font: inherit;
    font-size: 12.5px;
    padding: 6px 8px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--ink);
    cursor: pointer;
  }

  .scroll {
    overflow-y: auto;
    flex: 1 1 auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }
  thead th {
    position: sticky;
    top: 0;
    z-index: 2;
    background: var(--surface);
    text-align: left;
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10.5px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    padding: 8px 12px;
    border-bottom: 1px solid var(--rule);
  }
  thead th.num, tbody td.num {
    text-align: right;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  tbody td {
    padding: 8px 12px;
    border-bottom: 1px solid var(--rule);
    vertical-align: middle;
  }
  tbody tr { cursor: pointer; }
  tbody tr:hover, tbody tr.hover-sync { background: var(--row-hover); }
  tbody tr.selected { background: var(--row-active); }
  .cname { font-weight: 600; color: var(--ink); display: block; }
  .cmeta { font-size: 11.5px; color: var(--muted); display: block; }

  .badge {
    display: inline-block;
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10.5px;
    font-weight: 500;
    padding: 2px 6px;
    border-radius: 4px;
    white-space: nowrap;
  }
  .badge.city { background: var(--c-city-bg); color: var(--c-city); }
  .badge.county { background: var(--c-county-bg); color: var(--c-county); }
  .badge.mpo { background: var(--c-mpo-bg); color: var(--c-mpo); }

  .empty {
    padding: 26px 16px;
    text-align: center;
    color: var(--muted);
    font-size: 13px;
  }

  .indot-bar {
    padding: 10px 14px;
    border-top: 1px solid var(--rule);
    background: var(--surface-2);
    font-size: 12px;
    color: var(--ink-soft);
    line-height: 1.45;
  }
  .indot-bar b { color: var(--ink); }
  .indot-bar a { color: var(--accent); text-decoration: none; font-weight: 500; }
  .indot-bar a:hover { text-decoration: underline; }

  /* Custom Pin / Flag Markers */
  .pin-wrap {
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: transform 0.12s ease;
  }
  .pin-wrap:hover, .pin-wrap.is-hot, .pin-wrap.is-sel {
    transform: scale(1.22);
    z-index: 900 !important;
  }
  .city-dot {
    width: 13px;
    height: 13px;
    border-radius: 50%;
    background: var(--c-city);
    border: 2px solid #ffffff;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.38);
  }
  .pin-wrap.is-sel .city-dot {
    border-color: var(--ink);
    box-shadow: 0 0 0 2.5px #ffffff, 0 2px 6px rgba(0, 0, 0, 0.45);
  }
  .flag-pin {
    display: block;
    filter: drop-shadow(0 1.5px 2.5px rgba(0, 0, 0, 0.36));
  }
  .pin-wrap.is-sel .flag-pin {
    filter: drop-shadow(0 0 3px var(--ink)) drop-shadow(0 2px 4px rgba(0, 0, 0, 0.45));
  }

  /* Leaflet Popups & Tooltips */
  .leaflet-container { font-family: 'IBM Plex Sans', system-ui, sans-serif; }
  .leaflet-popup-content-wrapper {
    background: var(--surface);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 10px;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.22);
  }
  .leaflet-popup-tip { background: var(--surface); }
  .leaflet-popup-content { margin: 13px 15px; line-height: 1.48; min-width: 240px; }
  .leaflet-container a.leaflet-popup-close-button { color: var(--muted); padding: 6px 8px 0 0; }
  .leaflet-container a.leaflet-popup-close-button:hover { color: var(--ink); }

  .pop-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 3px; }
  .pop-title {
    font-family: 'IBM Plex Serif', Georgia, serif;
    font-size: 16.5px;
    font-weight: 600;
    color: var(--ink);
  }
  .pop-sub { font-size: 12px; color: var(--muted); margin-bottom: 8px; }
  .pop-row { font-size: 12.5px; margin-bottom: 4px; color: var(--ink-soft); }
  .pop-row b { color: var(--ink); font-weight: 600; }
  .pop-notes {
    font-size: 12.5px;
    color: var(--ink-soft);
    margin: 8px 0;
    padding-top: 7px;
    border-top: 1px solid var(--rule);
  }
  .pop-foot {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-top: 8px;
  }
  .src-badges { display: inline-flex; flex-wrap: wrap; gap: 4px; }
  .src-pill {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 10px;
    padding: 1.5px 5px;
    border-radius: 4px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--ink-soft);
  }
  .ext-link {
    color: var(--accent) !important;
    text-decoration: none;
    font-weight: 500;
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
  }
  .ext-link:hover { text-decoration: underline; }

  .leaflet-tooltip.pin-lbl {
    background: transparent;
    border: 0;
    box-shadow: none;
    color: var(--ink);
    font: 600 11px/1 'IBM Plex Sans', system-ui, sans-serif;
    text-shadow:
      -1px -1px 0 var(--surface),
       1px -1px 0 var(--surface),
      -1px  1px 0 var(--surface),
       1px  1px 0 var(--surface);
    padding: 0;
  }
  .leaflet-tooltip.hover-tip {
    background: var(--surface);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 7px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.16);
    padding: 6px 10px;
    font-size: 12.5px;
  }
  .leaflet-tooltip-top.hover-tip::before { border-top-color: var(--surface); }
  .leaflet-tooltip-bottom.hover-tip::before { border-bottom-color: var(--surface); }
  .leaflet-bar a {
    background: var(--surface) !important;
    color: var(--ink) !important;
    border-bottom-color: var(--rule) !important;
  }
  .leaflet-bar a:hover { background: var(--surface-2) !important; }
  .reset-ctrl a { font-size: 17px !important; line-height: 28px !important; }

  /* Footer / Methodology */
  .foot {
    margin-top: 18px;
    padding: 16px 18px;
    font-size: 12.5px;
    line-height: 1.6;
    color: var(--ink-soft);
  }
  .foot h3 {
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
    margin: 0 0 8px;
  }
  .foot p { margin: 0 0 8px; }
  .foot p:last-child { margin-bottom: 0; }
  .foot a { color: var(--accent); text-decoration: none; }
  .foot a:hover { text-decoration: underline; }
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <a class="back" href="index.html">&larr; By Right index</a>
    <span>INDIANA &middot; COMPLETE STREETS POLICY MAP</span>
  </div>

  <h1>Complete Streets Policies in Indiana</h1>
  <p class="sub">
    Every Indiana city, town, county, and regional Metropolitan Planning Organization (MPO) with a
    verified Complete Streets policy&mdash;color-coded by level of government. Click any dot or flag
    to inspect the policy and highlight its jurisdiction boundary.
  </p>

  <div class="panel kpis" id="kpis"></div>

  <div class="controls">
    <div class="seg" role="group" aria-label="Filter by jurisdiction level" id="levelSeg">
      <button type="button" data-level="all" aria-pressed="true">All</button>
      <button type="button" data-level="city" aria-pressed="false">
        <span class="sw-dot" style="background:var(--c-city)"></span>Cities &amp; Towns
      </button>
      <button type="button" data-level="county" aria-pressed="false">
        <svg class="sw-flag" viewBox="0 0 12 14" aria-hidden="true">
          <path d="M2 1v12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
          <path d="M2.5 1.5h8.5l-2.2 3.2 2.2 3.2H2.5z" fill="var(--c-county)"/>
        </svg>Counties
      </button>
      <button type="button" data-level="mpo" aria-pressed="false">
        <svg class="sw-flag" viewBox="0 0 12 14" aria-hidden="true">
          <path d="M2 1v12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
          <path d="M2.5 1.5h8.5l-2.2 3.2 2.2 3.2H2.5z" fill="var(--c-mpo)"/>
        </svg>MPOs
      </button>
    </div>

    <select class="sel" id="strengthSel" aria-label="Filter by policy strength">
      <option value="all">Policy type: All</option>
      <option value="ordinance">Binding Ordinance</option>
      <option value="resolution_policy">Resolution / Policy</option>
      <option value="plan">Plan-Integrated</option>
    </select>

    <select class="sel" id="sourceSel" aria-label="Filter by data source">
      <option value="all">Source: All trackers</option>
      <option value="SGA 2023">Smart Growth America (2023)</option>
      <option value="IDOH 2019">IDOH Map (2019)</option>
      <option value="not_sga">Missing from SGA (2023)</option>
    </select>

    <div class="spacer"></div>

    <div class="toggle-row">
      <button type="button" class="chip-btn" id="togBounds" aria-pressed="false">Show boundaries</button>
      <button type="button" class="chip-btn" id="togLabels" aria-pressed="false">Labels</button>
      <button type="button" class="chip-btn" id="togTheme" aria-pressed="false">Dark mode</button>
    </div>
  </div>

  <div class="cols">
    <div class="panel mapcard">
      <div id="map" role="region" aria-label="Interactive map of Indiana Complete Streets policies"></div>
      <div class="legendbar">
        <span class="leg-item"><span class="leg-dot"></span>City / Town</span>
        <span class="leg-item">
          <svg width="13" height="15" viewBox="0 0 14 16" aria-hidden="true">
            <path d="M2.5 1.5v13" stroke="var(--ink)" stroke-width="1.6" stroke-linecap="round"/>
            <path d="M3 2h9.5l-2.4 3.5 2.4 3.5H3z" fill="var(--c-county)"/>
          </svg>County
        </span>
        <span class="leg-item">
          <svg width="13" height="15" viewBox="0 0 14 16" aria-hidden="true">
            <path d="M2.5 1.5v13" stroke="var(--ink)" stroke-width="1.6" stroke-linecap="round"/>
            <path d="M3 2h9.5l-2.4 3.5 2.4 3.5H3z" fill="var(--c-mpo)"/>
          </svg>Regional MPO
        </span>
        <span class="leg-hint">Hover or click any marker to see its boundary</span>
      </div>
    </div>

    <aside class="panel sidecard">
      <div class="sidehead">
        <h2>Policy Directory</h2>
        <span id="dirCount"></span>
      </div>

      <div class="listbar">
        <input class="search" id="search" type="search" placeholder="Search city, county, MPO, or ordinance..." aria-label="Search policies">
        <select class="sort" id="sortSel" aria-label="Sort directory">
          <option value="level">By level</option>
          <option value="year_desc">Newest first</option>
          <option value="name_asc">Name (A&ndash;Z)</option>
          <option value="pop_desc">Population</option>
        </select>
      </div>

      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Jurisdiction</th>
              <th>Level</th>
              <th class="num">Year</th>
            </tr>
          </thead>
          <tbody id="rows"></tbody>
        </table>
      </div>

      <div class="indot-bar">
        <b>Statewide baseline &mdash; INDOT (2014):</b> Internal
        <a href="__INDOT_URL__" target="_blank" rel="noopener">Complete Streets Guideline &amp; Policy</a>
        for state highways. Local adoption in Indiana is voluntary.
      </div>
    </aside>
  </div>

  <footer class="panel foot">
    <h3>Methodology, Sources &amp; Caveats</h3>
    <p>
      <b>Sources:</b> Synthesizes
      <a href="__SGA_URL__" target="_blank" rel="noopener">Smart Growth America's National Complete Streets Coalition inventory</a>
      (<a href="__SGA_XLSX_URL__" target="_blank" rel="noopener">June 2023 Excel release</a>),
      the <a href="__IDOH_URL__" target="_blank" rel="noopener">Indiana Department of Health (IDOH) DNPA</a>
      <a href="__IDOH_MAP_URL__" target="_blank" rel="noopener">January 2019 Complete Streets map</a>,
      and direct review of municipal codes, county commissioner resolutions (Madison County, July 2023),
      city resolutions, and bi-state MPO policies (KIPDA in Clark/Floyd counties and OKI in Dearborn County).
    </p>
    <p>
      <b>What this measures&mdash;and doesn't:</b> Pins show formal, named Complete Streets policies
      (ordinances, resolutions, agency policies, and explicit plan commitments). Several Indiana
      communities without a standalone Complete Streets ordinance&mdash;such as Carmel, Fishers,
      Bloomington, and West Lafayette&mdash;deliver extensive multimodal infrastructure through Unified
      Development Ordinances, thoroughfare standards, or regional MPO funding rules.
    </p>
    <p>
      <b>Geography &amp; placement:</b> Municipal and county footprints and 2020 Census population counts
      come from US Census TIGERweb; regional MPO boundaries come from USDOT BTS (NTAD). Where a county or
      MPO hub shares the same city as a standalone municipal dot (e.g., Anderson / Madison County / MCCOG
      or Indianapolis / IMPO), the flag pin is offset slightly inside its jurisdiction so every marker stays
      individually clickable at statewide zoom. Compiled __BUILT_AT__.
    </p>
  </footer>
</div>

<script>
const PAYLOAD = __PAYLOAD_JSON__;

const LEVEL_LABELS = { city: "City / Town", county: "County", mpo: "MPO" };
const LEVEL_ORDER = { mpo: 0, county: 1, city: 2 };

const state = {
  level: "all",
  strength: "all",
  source: "all",
  query: "",
  sort: "level",
  showBounds: false,
  showLabels: false,
  dark: false,
  selectedId: null
};

const $ = id => document.getElementById(id);
const nf = n => n == null ? "\u2014" : Number(n).toLocaleString("en-US");
function esc(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}
function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function levelColor(level) {
  if (level === "city") return cssVar("--c-city");
  if (level === "county") return cssVar("--c-county");
  return cssVar("--c-mpo");
}

// --- Marker Icon Builders ---------------------------------------------------

function flagSvg(colorVar) {
  return (
    `<svg class="flag-pin" width="24" height="28" viewBox="0 0 24 28" aria-hidden="true">` +
    `<path d="M5 2.5V26" stroke="#ffffff" stroke-width="4" stroke-linecap="round"/>` +
    `<path d="M5 2.5V26" stroke="#1e241b" stroke-width="2" stroke-linecap="round"/>` +
    `<path d="M5.8 3.5H21.5L17.4 9.5L21.5 15.5H5.8Z" fill="var(${colorVar})" stroke="#ffffff" stroke-width="1.7" stroke-linejoin="round"/>` +
    `<circle cx="5" cy="25.8" r="2.1" fill="#1e241b" stroke="#ffffff" stroke-width="1"/>` +
    `</svg>`
  );
}

function makeMarkerIcon(entry, isSel) {
  const cls = "pin-wrap" + (isSel ? " is-sel" : "");
  if (entry.level === "city") {
    return L.divIcon({
      className: "",
      html: `<div class="${cls}" data-pin="${entry.id}"><div class="city-dot"></div></div>`,
      iconSize: [18, 18],
      iconAnchor: [9, 9],
      popupAnchor: [0, -10]
    });
  }
  const colorVar = entry.level === "county" ? "--c-county" : "--c-mpo";
  return L.divIcon({
    className: "",
    html: `<div class="${cls}" data-pin="${entry.id}">${flagSvg(colorVar)}</div>`,
    iconSize: [24, 28],
    iconAnchor: [5, 26],
    popupAnchor: [7, -24]
  });
}

// --- Leaflet Map Setup ------------------------------------------------------

const HOME_CENTER = [39.82, -86.18];
const HOME_ZOOM = 7;

const map = L.map("map", {
  center: HOME_CENTER,
  zoom: HOME_ZOOM,
  minZoom: 6,
  maxZoom: 14,
  zoomSnap: 0.5
});

const LIGHT_TILES = "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png";
const DARK_TILES = "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png";
const TILE_ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>';

let tileLayer = L.tileLayer(LIGHT_TILES, {
  subdomains: "abcd",
  maxZoom: 19,
  attribution: TILE_ATTR
}).addTo(map);

map.createPane("countiesPane").style.zIndex = 350;
map.createPane("boundsPane").style.zIndex = 375;
map.createPane("hoverBoundPane").style.zIndex = 385;
map.createPane("statePane").style.zIndex = 395;

// Custom Reset View control
const ResetControl = L.Control.extend({
  options: { position: "topleft" },
  onAdd: function () {
    const bar = L.DomUtil.create("div", "leaflet-bar reset-ctrl");
    const a = L.DomUtil.create("a", "", bar);
    a.href = "#";
    a.title = "Reset view to Indiana";
    a.setAttribute("aria-label", "Reset view to Indiana");
    a.innerHTML = "&#8962;";
    L.DomEvent.disableClickPropagation(bar);
    L.DomEvent.on(a, "click", e => {
      L.DomEvent.preventDefault(e);
      clearSelection();
      map.setView(HOME_CENTER, HOME_ZOOM);
    });
    return bar;
  }
});
map.addControl(new ResetControl());

const countiesGroup = L.layerGroup().addTo(map);
const stateGroup = L.layerGroup().addTo(map);
const allBoundsGroup = L.layerGroup(); // Added only when "Show boundaries" is toggled ON
const focusBoundGroup = L.layerGroup().addTo(map); // Shows boundary for hovered/selected pin
const markersGroup = L.layerGroup().addTo(map);

let countyGeoLayer = null;
let stateGeoLayer = null;
const markerById = new Map();
const entryById = new Map(PAYLOAD.entries.map(e => [e.id, e]));

function buildBackdropLayers() {
  countiesGroup.clearLayers();
  countyGeoLayer = L.geoJSON(PAYLOAD.counties, {
    pane: "countiesPane",
    interactive: false,
    style: () => ({
      color: cssVar("--c-county-line"),
      weight: 0.7,
      opacity: 0.42,
      fillOpacity: 0
    })
  }).addTo(countiesGroup);

  stateGroup.clearLayers();
  stateGeoLayer = L.geoJSON(PAYLOAD.state, {
    pane: "statePane",
    interactive: false,
    style: () => ({
      color: cssVar("--c-state"),
      weight: 1.75,
      opacity: 0.68,
      fillOpacity: 0
    })
  }).addTo(stateGroup);
}

function boundaryStyle(level, emphasized) {
  const c = levelColor(level);
  return {
    color: c,
    weight: emphasized ? 2.2 : 1.3,
    dashArray: level === "mpo" ? "5,4" : level === "county" ? "3,3" : null,
    opacity: emphasized ? 0.92 : 0.65,
    fillColor: c,
    fillOpacity: emphasized ? 0.18 : 0.10
  };
}

function drawFocusBoundary(id) {
  focusBoundGroup.clearLayers();
  const targetId = id || state.selectedId;
  if (!targetId) return;
  const feat = PAYLOAD.boundaries[targetId];
  const entry = entryById.get(targetId);
  if (!feat || !entry) return;
  L.geoJSON(feat, {
    pane: "hoverBoundPane",
    interactive: false,
    style: () => boundaryStyle(entry.level, true)
  }).addTo(focusBoundGroup);
}

function buildAllBoundsLayer(entries) {
  allBoundsGroup.clearLayers();
  for (const entry of entries) {
    const feat = PAYLOAD.boundaries[entry.id];
    if (!feat) continue;
    L.geoJSON(feat, {
      pane: "boundsPane",
      interactive: false,
      style: () => boundaryStyle(entry.level, false)
    }).addTo(allBoundsGroup);
  }
}

// --- Popups -----------------------------------------------------------------

function popupHtml(entry) {
  const yr = entry.year
    ? (entry.updated_year ? `${entry.year} (updated ${entry.updated_year})` : String(entry.year))
    : "Pre-2019 (exact year unverified)";
  const popLine = entry.pop
    ? `<div class="pop-row"><b>2020 Census pop.:</b> ${nf(entry.pop)}</div>`
    : "";
  const mpoLine = entry.level === "city"
    ? `<div class="pop-row"><b>Complete Streets MPO:</b> ${entry.mpo_umbrella ? esc(entry.mpo_umbrella) : "None (standalone local policy)"}</div>`
    : entry.level === "mpo" && entry.mapped_cities.length
      ? `<div class="pop-row"><b>Mapped cities inside MPO:</b> ${esc(entry.mapped_cities.join(", "))}</div>`
      : "";
  const link = entry.source_url
    ? `<a class="ext-link" href="${esc(entry.source_url)}" target="_blank" rel="noopener">View source &rarr;</a>`
    : "";

  return `
    <div class="pop-head">
      <span class="pop-title">${esc(entry.name)}</span>
      <span class="badge ${entry.level}">${esc(LEVEL_LABELS[entry.level])}</span>
    </div>
    <div class="pop-sub">${esc(entry.subtitle)}</div>
    <div class="pop-row"><b>Policy:</b> ${esc(entry.instrument)}</div>
    <div class="pop-row"><b>Type &amp; Year:</b> ${esc(entry.policy_type_label)} &middot; ${esc(yr)}</div>
    ${popLine}
    ${mpoLine}
    <div class="pop-notes">${esc(entry.notes)}</div>
    <div class="pop-foot">
      <div class="src-badges">${entry.sources.map(s => `<span class="src-pill">${esc(s)}</span>`).join("")}</div>
      ${link}
    </div>
  `;
}

// --- Filtering & Sorting ----------------------------------------------------

function matchesFilter(e) {
  if (state.level !== "all" && e.level !== state.level) return false;
  if (state.strength !== "all" && e.policy_strength !== state.strength) return false;
  if (state.source === "not_sga") {
    if (e.sources.includes("SGA 2023")) return false;
  } else if (state.source !== "all") {
    if (!e.sources.includes(state.source)) return false;
  }
  if (state.query) {
    const q = state.query.toLowerCase();
    const hay = [
      e.name, e.full_name, e.subtitle, e.instrument, e.policy_type_label,
      e.mpo_umbrella || "", e.notes, ...(e.sources || []), ...(e.mapped_cities || [])
    ].join(" ").toLowerCase();
    if (!hay.includes(q)) return false;
  }
  return true;
}

function filteredEntries() {
  const arr = PAYLOAD.entries.filter(matchesFilter);
  const cmpName = (a, b) => a.name.localeCompare(b.name);
  if (state.sort === "name_asc") return arr.sort(cmpName);
  if (state.sort === "pop_desc") return arr.sort((a, b) => ((b.pop || -1) - (a.pop || -1)) || cmpName(a, b));
  if (state.sort === "year_desc") {
    return arr.sort((a, b) => {
      const ya = a.updated_year || a.year || -1;
      const yb = b.updated_year || b.year || -1;
      return (yb - ya) || cmpName(a, b);
    });
  }
  // Default: grouped by level (MPO -> County -> City) then alphabetical
  return arr.sort((a, b) => (LEVEL_ORDER[a.level] - LEVEL_ORDER[b.level]) || cmpName(a, b));
}

// --- Rendering --------------------------------------------------------------

function renderKpis(entries) {
  const cities = entries.filter(e => e.level === "city");
  const counties = entries.filter(e => e.level === "county");
  const mpos = entries.filter(e => e.level === "mpo");
  const ordCount = cities.filter(e => e.policy_strength === "ordinance").length;
  const cityPop = cities.reduce((acc, e) => acc + (e.pop || 0), 0);
  const popPct = (100 * cityPop / PAYLOAD.meta.indiana_pop_2020).toFixed(1);

  $("kpis").innerHTML = `
    <div class="kpi">
      <div class="k">Cities &amp; Towns</div>
      <div class="v" style="color:var(--c-city)">${cities.length}</div>
      <div class="n">${ordCount} binding ordinances &middot; ${cityPop >= 1e6 ? (cityPop / 1e6).toFixed(2) + "M" : nf(cityPop)} pop. (${popPct}%)</div>
    </div>
    <div class="kpi">
      <div class="k">Counties</div>
      <div class="v" style="color:var(--c-county)">${counties.length}</div>
      <div class="n">Madison Co. (2023) &middot; + Marion Co. via Indy Unigov</div>
    </div>
    <div class="kpi">
      <div class="k">Regional MPOs</div>
      <div class="v" style="color:var(--c-mpo)">${mpos.length}</div>
      <div class="n">Includes bi-state KIPDA &amp; OKI policies</div>
    </div>
    <div class="kpi">
      <div class="k">Total Mapped</div>
      <div class="v">${entries.length}<span style="font-size:15px;color:var(--muted)"> / ${PAYLOAD.meta.total_count}</span></div>
      <div class="n">+ INDOT statewide guideline (2014)</div>
    </div>
  `;
}

function renderMarkers(entries) {
  markersGroup.clearLayers();
  markerById.clear();

  // Draw cities first, then counties and MPO flags on top so flags stay crisp.
  const drawOrder = [...entries].sort((a, b) => {
    const z = { city: 0, county: 1, mpo: 2 };
    return z[a.level] - z[b.level];
  });

  for (const entry of drawOrder) {
    const isSel = state.selectedId === entry.id;
    const mk = L.marker([entry.lat, entry.lon], {
      icon: makeMarkerIcon(entry, isSel),
      zIndexOffset: entry.level === "mpo" ? 300 : entry.level === "county" ? 200 : 100
    }).addTo(markersGroup);

    mk.bindPopup(popupHtml(entry), { maxWidth: 320, autoPanPadding: [24, 24] });

    const yr = entry.year ? (entry.updated_year ? `${entry.year}/${String(entry.updated_year).slice(-2)}` : String(entry.year)) : "Pre-2019";
    if (state.showLabels) {
      mk.bindTooltip(esc(entry.name), {
        permanent: true,
        direction: "right",
        offset: entry.level === "city" ? [8, 0] : [18, -12],
        className: "pin-lbl"
      });
    } else {
      mk.bindTooltip(
        `<b>${esc(entry.name)}</b><br><span style="color:${levelColor(entry.level)};font-weight:600">${esc(LEVEL_LABELS[entry.level])}</span> &middot; ${esc(entry.policy_type_label)} (${esc(yr)})`,
        {
          className: "hover-tip",
          direction: "top",
          offset: entry.level === "city" ? [0, -8] : [6, -24]
        }
      );
    }

    mk.on("mouseover", () => {
      drawFocusBoundary(entry.id);
      const row = document.querySelector(`tr[data-id="${entry.id}"]`);
      if (row) row.classList.add("hover-sync");
    });
    mk.on("mouseout", () => {
      drawFocusBoundary(null);
      const row = document.querySelector(`tr[data-id="${entry.id}"]`);
      if (row) row.classList.remove("hover-sync");
    });
    mk.on("click", () => {
      selectEntry(entry.id, false);
    });
    mk.on("popupclose", () => {
      if (state.selectedId === entry.id) {
        state.selectedId = null;
        drawFocusBoundary(null);
        syncSelectionUI();
      }
    });

    markerById.set(entry.id, mk);
  }

  buildAllBoundsLayer(entries);
}

function renderTable(entries) {
  $("dirCount").textContent = `${entries.length} of ${PAYLOAD.meta.total_count}`;
  if (!entries.length) {
    $("rows").innerHTML = '<tr><td colspan="3" class="empty">No policies match the current filters.</td></tr>';
    return;
  }

  $("rows").innerHTML = entries.map(e => {
    const yr = e.year ? (e.updated_year ? `${e.year}/${String(e.updated_year).slice(-2)}` : String(e.year)) : "Pre-'19";
    const selCls = state.selectedId === e.id ? "selected" : "";
    const meta = e.level === "city"
      ? `${e.subtitle} · ${e.policy_type_label}`
      : `${e.policy_type_label}`;
    return `<tr data-id="${e.id}" class="${selCls}">
      <td>
        <span class="cname">${esc(e.name)}</span>
        <span class="cmeta">${esc(meta)}</span>
      </td>
      <td><span class="badge ${e.level}">${esc(LEVEL_LABELS[e.level])}</span></td>
      <td class="num">${esc(yr)}</td>
    </tr>`;
  }).join("");

  for (const tr of $("rows").querySelectorAll("tr[data-id]")) {
    const id = tr.dataset.id;
    tr.addEventListener("mouseenter", () => {
      drawFocusBoundary(id);
      const el = document.querySelector(`[data-pin="${id}"]`);
      if (el) el.classList.add("is-hot");
    });
    tr.addEventListener("mouseleave", () => {
      drawFocusBoundary(null);
      const el = document.querySelector(`[data-pin="${id}"]`);
      if (el) el.classList.remove("is-hot");
    });
    tr.addEventListener("click", () => selectEntry(id, true));
  }
}

function syncSelectionUI() {
  for (const tr of document.querySelectorAll("tr[data-id]")) {
    tr.classList.toggle("selected", tr.dataset.id === state.selectedId);
  }
  for (const el of document.querySelectorAll("[data-pin]")) {
    el.classList.toggle("is-sel", el.dataset.pin === state.selectedId);
  }
}

function selectEntry(id, panToPin) {
  state.selectedId = id;
  const entry = entryById.get(id);
  const mk = markerById.get(id);
  drawFocusBoundary(id);
  syncSelectionUI();

  if (panToPin && entry && mk) {
    const targetZoom = entry.level === "mpo" ? 8.5 : entry.level === "county" ? 9.5 : 10.5;
    map.setView([entry.lat, entry.lon], Math.max(map.getZoom(), targetZoom), { animate: true });
    mk.openPopup();
  }

  const row = document.querySelector(`tr[data-id="${id}"]`);
  if (row) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function clearSelection() {
  state.selectedId = null;
  map.closePopup();
  focusBoundGroup.clearLayers();
  syncSelectionUI();
}

function renderAll() {
  const entries = filteredEntries();
  if (state.selectedId && !entries.some(e => e.id === state.selectedId)) {
    state.selectedId = null;
    map.closePopup();
    focusBoundGroup.clearLayers();
  }
  renderKpis(entries);
  renderMarkers(entries);
  renderTable(entries);
  drawFocusBoundary(null);
  syncSelectionUI();
}

function applyTheme(dark) {
  state.dark = dark;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("togTheme").setAttribute("aria-pressed", String(dark));
  $("togTheme").textContent = dark ? "Light mode" : "Dark mode";

  map.removeLayer(tileLayer);
  tileLayer = L.tileLayer(dark ? DARK_TILES : LIGHT_TILES, {
    subdomains: "abcd",
    maxZoom: 19,
    attribution: TILE_ATTR
  }).addTo(map);

  requestAnimationFrame(() => {
    if (countyGeoLayer) countyGeoLayer.setStyle({ color: cssVar("--c-county-line") });
    if (stateGeoLayer) stateGeoLayer.setStyle({ color: cssVar("--c-state") });
    if (state.showBounds) buildAllBoundsLayer(filteredEntries());
    drawFocusBoundary(null);
  });
}

// --- Event Wiring -----------------------------------------------------------

for (const btn of $("levelSeg").querySelectorAll("button")) {
  btn.addEventListener("click", () => {
    state.level = btn.dataset.level;
    for (const o of $("levelSeg").querySelectorAll("button")) {
      o.setAttribute("aria-pressed", String(o === btn));
    }
    renderAll();
  });
}

$("strengthSel").addEventListener("change", e => {
  state.strength = e.target.value;
  renderAll();
});

$("sourceSel").addEventListener("change", e => {
  state.source = e.target.value;
  renderAll();
});

$("search").addEventListener("input", e => {
  state.query = e.target.value.trim();
  renderAll();
});

$("sortSel").addEventListener("change", e => {
  state.sort = e.target.value;
  renderAll();
});

$("togBounds").addEventListener("click", () => {
  state.showBounds = !state.showBounds;
  $("togBounds").setAttribute("aria-pressed", String(state.showBounds));
  if (state.showBounds) map.addLayer(allBoundsGroup);
  else map.removeLayer(allBoundsGroup);
});

$("togLabels").addEventListener("click", () => {
  state.showLabels = !state.showLabels;
  $("togLabels").setAttribute("aria-pressed", String(state.showLabels));
  renderMarkers(filteredEntries());
  syncSelectionUI();
});

$("togTheme").addEventListener("click", () => applyTheme(!state.dark));

document.addEventListener("keydown", e => {
  if (e.key === "Escape" && state.selectedId) clearSelection();
});

// Boot
buildBackdropLayers();
const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
if (prefersDark) applyTheme(true);
renderAll();
</script>
</body>
</html>
"""


def render_html(payload: dict[str, Any]) -> str:
    """Inject payload JSON and verified source links into the self-contained HTML."""
    meta = payload["meta"]
    payload_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    html = HTML_TEMPLATE
    replacements = {
        "__PAYLOAD_JSON__": payload_json,
        "__INDOT_URL__": meta["indot_url"],
        "__SGA_URL__": meta["sga_url"],
        "__SGA_XLSX_URL__": meta["sga_xlsx_url"],
        "__IDOH_URL__": meta["idoh_url"],
        "__IDOH_MAP_URL__": meta["idoh_map_url"],
        "__BUILT_AT__": meta["built_at"],
    }
    for token, value in replacements.items():
        html = html.replace(token, value)
    return html


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-fetch Census TIGERweb and USDOT BTS MPO boundaries instead of using the cache.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help=f"Output HTML path (default: {DEFAULT_OUT}).",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the generated HTML map in the default browser.",
    )
    args = parser.parse_args()

    bundle = load_or_fetch_geometries(refresh=args.refresh)
    payload = build_payload(bundle)

    entries = payload["entries"]
    cities = [e for e in entries if e["level"] == "city"]
    counties = [e for e in entries if e["level"] == "county"]
    mpos = [e for e in entries if e["level"] == "mpo"]

    assert len(cities) == len(MUNICIPALITIES)
    assert len(counties) == len(COUNTIES)
    assert len(mpos) == len(MPOS)
    assert len(payload["counties"]["features"]) == 92

    html = render_html(payload)
    args.out.write_text(html, encoding="utf-8")

    city_pop = sum(e["pop"] for e in cities)
    print(f"Built {args.out} ({args.out.stat().st_size:,} bytes)")
    print(
        f"  Total policies: {len(entries)} "
        f"({len(cities)} cities/towns, {len(counties)} county, {len(mpos)} MPOs)"
    )
    print(
        f"  City/Town 2020 Census pop: {city_pop:,} "
        f"({100 * city_pop / payload['meta']['indiana_pop_2020']:.1f}% of Indiana)"
    )

    if args.open:
        webbrowser.open(args.out.resolve().as_uri())


if __name__ == "__main__":
    main()
