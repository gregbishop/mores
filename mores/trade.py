"""Deterministic terrain paths and route-weighted foreign contact."""
import heapq
import math

import numpy as np

from .terrain import _FOREST, _MARSH, _RIVER


def _search(field, start, cfg):
    h, w = field.elevation.shape
    costs = np.ones((h, w))
    costs[field.kinds == _FOREST] = cfg.forest_cost
    costs[field.kinds == _MARSH] = cfg.marsh_cost
    costs[field.kinds == _RIVER] = cfg.river_cost
    costs[field.sea] = cfg.sea_cost
    distance = np.full((h, w), np.inf)
    previous = np.full((h, w, 2), -1, dtype=np.int32)
    distance[start] = 0
    queue = [(0.0, *start)]
    sx, sy = field.world.width / w, field.world.height / h
    while queue:
        cost, y, x = heapq.heappop(queue)
        if cost != distance[y, x]:
            continue
        for dy, dx in ((-1,0),(0,-1),(0,1),(1,0),(-1,-1),(-1,1),(1,-1),(1,1)):
            ny, nx = y + dy, x + dx
            if not (0 <= ny < h and 0 <= nx < w):
                continue
            slope = abs(float(field.elevation[ny,nx] - field.elevation[y,x]))
            step = math.hypot(dx*sx,dy*sy) * (0.5*(costs[y,x]+costs[ny,nx]) + cfg.slope_cost*slope)
            candidate = cost + step
            if candidate <= cfg.range and candidate < distance[ny,nx]:
                distance[ny,nx] = candidate
                previous[ny,nx] = (y,x)
                heapq.heappush(queue,(candidate,ny,nx))
    return distance, previous


def route(field, start, end, cfg, *, search=None):
    origin, destination = field.cell_of(*start), field.cell_of(*end)
    distance, previous = search if search is not None else _search(field, origin, cfg)
    cost = float(distance[destination])
    if not math.isfinite(cost):
        return None
    cells = [destination]
    while cells[-1] != origin:
        cells.append(tuple(int(v) for v in previous[cells[-1]]))
    h,w = field.elevation.shape
    points = [[(x+0.5)*field.world.width/w,(y+0.5)*field.world.height/h] for y,x in reversed(cells)]
    points[0] = list(start)
    if len(points) == 1:
        points.append(list(end))
    else:
        points[-1] = list(end)
    return {"cost":max(math.dist(start,end) if origin == destination else cost,0.001),"points":points}


def network(field, positions, cfg, cache):
    count=len(positions)
    distances=np.full((count,count),np.inf)
    np.fill_diagonal(distances,0)
    routes=[]
    for i,(a,x,y) in enumerate(positions):
        key=(field.cell_of(x,y),cfg)
        if key not in cache:
            cache[key]=_search(field,key[0],cfg)
        for j in range(i+1,count):
            b,bx,by=positions[j]
            found=route(field,(x,y),(bx,by),cfg,search=cache[key])
            if found is not None and found['cost'] <= cfg.range:
                distances[i,j]=distances[j,i]=found['cost']
                routes.append({"a":a,"b":b,**found})
    return distances,routes


def weighted_choices(draws, costs):
    weights=np.divide(1.0,costs,out=np.zeros_like(costs,dtype=float),where=(costs>0)&np.isfinite(costs))
    totals=weights.sum(axis=1,keepdims=True)
    cumulative=np.cumsum(weights/np.maximum(totals,1e-12),axis=1)
    return np.minimum((draws[:,None] >= cumulative).sum(axis=1),costs.shape[1]-1)


def route_segments(routes):
    """Build geometry once for a year's founding candidates."""
    return np.asarray([(a, b) for route in routes
                       for a, b in zip(route['points'], route['points'][1:])], dtype=float).reshape(-1, 2, 2)


def proximity(point, segments):
    """A bounded founding bonus, strongest directly on an existing route."""
    if not len(segments):
        return 0.0
    starts = segments[:, 0]
    direction = segments[:, 1] - starts
    squared = (direction * direction).sum(axis=1)
    along = np.divide(((np.asarray(point) - starts) * direction).sum(axis=1), squared,
                      out=np.zeros(len(segments)), where=squared > 0)
    nearest = starts + np.clip(along, 0, 1)[:, None] * direction
    distance = np.linalg.norm(nearest - point, axis=1).min()
    return 1.0 / (1.0 + float(distance))
