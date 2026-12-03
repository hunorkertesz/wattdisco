# The climb files

The files in this folder (`climb-*.json`) describe four real roads: each road's length, its gradient every
100 m, its bends every 10 m, and the hairpins and places along it by distance from the start. They hold no
coordinates. `tools/make_climbs.py` builds them from two free sources.

## The road: OpenStreetMap

The roads' shape, the hairpins and the place names come from OpenStreetMap.
© OpenStreetMap contributors. <https://www.openstreetmap.org/copyright>

These files are a database derived from OpenStreetMap, so they are made available under the
**Open Database License 1.0** (ODbL): <https://opendatacommons.org/licenses/odbl/1-0/>.
Any rights in the individual contents of the database are licensed under the Database Contents License:
<https://opendatacommons.org/licenses/dbcl/1-0/>.

This licence applies to these data files only. The Watt Disco app around them is licensed separately (see
`LICENSE` at the top of the repository).

## The heights: Copernicus DEM

The gradients are worked out from the Copernicus DEM GLO-30 (the public copy on AWS Open Data), which may be
used free of charge with this credit:

© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European
Union and ESA; all rights reserved.

## Names

The climbs are named after the places they climb to. They are not connected with, or endorsed by, any race,
event or organiser.
