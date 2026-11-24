"""Tool 6: 3D clash verification, IFC/DXF inspection, and 3D A* corridor path router."""

from __future__ import annotations

import heapq
import math
from typing import Any

from ._common import finite_float, make_result, nonnegative_float, positive_float


def _dist3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
  return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _point_in_aabb_expanded(
    pt: tuple[float, float, float],
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
    pad: float,
) -> bool:
  return (
      lo[0] - pad <= pt[0] <= hi[0] + pad
      and lo[1] - pad <= pt[1] <= hi[1] + pad
      and lo[2] - pad <= pt[2] <= hi[2] + pad
  )


def _route_single_grid_astar(
    start: tuple[float, float, float],
    goal: tuple[float, float, float],
    step: float,
    bounds_lo: tuple[float, float, float],
    bounds_hi: tuple[float, float, float],
    obstacles_aabb: list[tuple[tuple[float, float, float], tuple[float, float, float]]],
    pad: float,
    bend_penalty: float,
    max_nodes: int,
) -> list[tuple[float, float, float]] | None:
  """3D orthogonal A* on a uniform grid with bend penalty."""
  def snap(pt: tuple[float, float, float]) -> tuple[int, int, int]:
    return (
        int(round((pt[0] - bounds_lo[0]) / step)),
        int(round((pt[1] - bounds_lo[1]) / step)),
        int(round((pt[2] - bounds_lo[2]) / step)),
    )

  def to_world(cell: tuple[int, int, int]) -> tuple[float, float, float]:
    return (
        bounds_lo[0] + cell[0] * step,
        bounds_lo[1] + cell[1] * step,
        bounds_lo[2] + cell[2] * step,
    )

  max_ix = int(math.floor((bounds_hi[0] - bounds_lo[0]) / step)) + 1
  max_iy = int(math.floor((bounds_hi[1] - bounds_lo[1]) / step)) + 1
  max_iz = int(math.floor((bounds_hi[2] - bounds_lo[2]) / step)) + 1

  s_cell = snap(start)
  g_cell = snap(goal)

  blocked_cache: dict[tuple[int, int, int], bool] = {}

  def is_blocked(cell: tuple[int, int, int]) -> bool:
    if cell == s_cell or cell == g_cell:
      return False
    if cell in blocked_cache:
      return blocked_cache[cell]
    if not (0 <= cell[0] <= max_ix and 0 <= cell[1] <= max_iy and 0 <= cell[2] <= max_iz):
      blocked_cache[cell] = True
      return True
    pt = to_world(cell)
    for lo, hi in obstacles_aabb:
      if _point_in_aabb_expanded(pt, lo, hi, pad):
        blocked_cache[cell] = True
        return True
    blocked_cache[cell] = False
    return False

  dirs = (
      (1, 0, 0), (-1, 0, 0),
      (0, 1, 0), (0, -1, 0),
      (0, 0, 1), (0, 0, -1),
  )

  def h(cell: tuple[int, int, int]) -> float:
    return (abs(cell[0] - g_cell[0]) + abs(cell[1] - g_cell[1]) + abs(cell[2] - g_cell[2])) * step

  # State: (cell, last_dir_idx or -1)
  pq: list[tuple[float, float, tuple[int, int, int], int]] = [(h(s_cell), 0.0, s_cell, -1)]
  best_g: dict[tuple[tuple[int, int, int], int], float] = {(s_cell, -1): 0.0}
  parent: dict[tuple[tuple[int, int, int], int], tuple[tuple[int, int, int], int] | None] = {(s_cell, -1): None}
  expanded = 0

  while pq and expanded < max_nodes:
    _, g_val, cell, last_dir = heapq.heappop(pq)
    if g_val > best_g.get((cell, last_dir), float("inf")) + 1e-12:
      continue
    if cell == g_cell:
      raw_cells = []
      cur: tuple[tuple[int, int, int], int] | None = (cell, last_dir)
      while cur is not None:
        raw_cells.append(cur[0])
        cur = parent[cur]
      raw_cells.reverse()
      # Compress collinear waypoints
      pts = [start]
      for c in raw_cells[1:-1]:
        pts.append(to_world(c))
      pts.append(goal)
      compressed = [pts[0]]
      for p in pts[1:]:
        if _dist3(p, compressed[-1]) > 1e-9:
          if len(compressed) >= 2:
            v1 = (
                compressed[-1][0] - compressed[-2][0],
                compressed[-1][1] - compressed[-2][1],
                compressed[-1][2] - compressed[-2][2],
            )
            v2 = (
                p[0] - compressed[-1][0],
                p[1] - compressed[-1][1],
                p[2] - compressed[-1][2],
            )
            n1 = math.sqrt(v1[0] ** 2 + v1[1] ** 2 + v1[2] ** 2)
            n2 = math.sqrt(v2[0] ** 2 + v2[1] ** 2 + v2[2] ** 2)
            if n1 > 1e-9 and n2 > 1e-9:
              cos_ang = (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (n1 * n2)
              if cos_ang > 1.0 - 1e-9:
                compressed[-1] = p
                continue
          compressed.append(p)
      return compressed

    expanded += 1
    for d_idx, d in enumerate(dirs):
      nxt = (cell[0] + d[0], cell[1] + d[1], cell[2] + d[2])
      if is_blocked(nxt):
        continue
      turn_cost = bend_penalty if (last_dir != -1 and d_idx != last_dir) else 0.0
      ng = g_val + step + turn_cost
      key = (nxt, d_idx)
      if ng < best_g.get(key, float("inf")):
        best_g[key] = ng
        parent[key] = (cell, last_dir)
        heapq.heappush(pq, (ng + h(nxt), ng, nxt, d_idx))
  return None


def route_3d(payload: dict[str, Any]) -> dict[str, Any]:
  """Prioritized 3D orthogonal A* multi-route planner with automatic clash self-verification."""
  import edt_kernels  # type: ignore

  step = positive_float(payload.get("grid_step_m", 0.5), "grid_step_m")
  bounds_lo = tuple(finite_float(v, "bounds_lo") for v in payload["bounds_lo_m"])
  bounds_hi = tuple(finite_float(v, "bounds_hi") for v in payload["bounds_hi_m"])
  bend_penalty = nonnegative_float(payload.get("bend_penalty_m", 0.5), "bend_penalty_m")
  max_nodes = max(500, int(payload.get("max_nodes_per_route", 30000)))
  obstacles = list(payload.get("obstacles") or [])
  requests = list(payload.get("routes") or [])

  verifier = edt_kernels.SpatialClashAndClearanceVerifier(epsilon_geom=1e-6)
  prepared_obs = [verifier.prepare(o) for o in obstacles]
  obs_aabbs = [o["aabb"] for o in prepared_obs]

  # Sort larger radius routes first (prioritized planning heuristic)
  ordered = sorted(
      requests,
      key=lambda r: (-float(r.get("radius_m", 0.05)), str(r.get("id", ""))),
  )

  planned_routes = []
  route_primitives = []
  failed_ids = []

  for req in ordered:
    rid = str(req["id"])
    start = tuple(finite_float(v, "start") for v in req["start_m"])
    goal = tuple(finite_float(v, "goal") for v in req["goal_m"])
    rad = nonnegative_float(req.get("radius_m", 0.05), "radius_m")
    clr = nonnegative_float(req.get("clearance_m", 0.05), "clearance_m")
    pad = rad + clr

    waypoints = _route_single_grid_astar(
        start, goal, step, bounds_lo, bounds_hi, obs_aabbs, pad, bend_penalty, max_nodes
    )
    if waypoints is None:
      failed_ids.append(rid)
      planned_routes.append({"id": rid, "status": "fail", "reason": "no_path_found_on_grid"})
      continue

    total_len = math.fsum(_dist3(a, b) for a, b in zip(waypoints, waypoints[1:]))
    bends = max(0, len(waypoints) - 2)
    planned_routes.append({
        "id": rid,
        "status": "pass",
        "waypoints_m": [list(p) for p in waypoints],
        "total_length_m": total_len,
        "bend_count": bends,
        "radius_m": rad,
        "clearance_m": clr,
    })

    # Convert route segments to capsules and add to dynamic obstacle set
    for s_idx, (p0, p1) in enumerate(zip(waypoints, waypoints[1:])):
      prim = {
          "id": f"route_{rid}_seg_{s_idx}",
          "kind": "capsule",
          "unit": "m",
          "a": p0,
          "b": p1,
          "radius": rad,
      }
      route_primitives.append((rid, clr, prim))
      prep = verifier.prepare(prim)
      obs_aabbs.append(prep["aabb"])

  # Independent self-check of all generated routes against obstacles and other routes
  all_prims = list(obstacles) + [p for _, _, p in route_primitives]
  clearance_map = {p["id"]: clr for _, clr, p in route_primitives}
  route_owner = {p["id"]: rid for rid, _, p in route_primitives}

  def pair_clearance(id_a: str, id_b: str) -> float:
    # Skip consecutive segments belonging to the same route
    if id_a in route_owner and id_b in route_owner and route_owner[id_a] == route_owner[id_b]:
      return 0.0
    return max(clearance_map.get(id_a, 0.0), clearance_map.get(id_b, 0.0))

  # Filter self-check to pairs not belonging to the same route
  cert = verifier.verify(all_prims, clearance=pair_clearance)
  external_clashes = [
      w for w in cert["witnesses"]
      if w["status"] != "pass"
      and not (
          w["object_a"] in route_owner
          and w["object_b"] in route_owner
          and route_owner[w["object_a"]] == route_owner[w["object_b"]]
      )
  ]

  if failed_ids or any(w["status"] == "fail" for w in external_clashes):
    overall = "fail"
  elif external_clashes:
    overall = "indeterminate"
  else:
    overall = "pass"

  return make_result(
      tool="geom_bim_kernel",
      op="route_3d",
      status=overall,
      data={
          "routes": planned_routes,
          "failed_route_ids": failed_ids,
          "clash_witnesses_nonpass": external_clashes,
          "grid_step_m": step,
      },
      assumptions=[
          "Orthogonal 3D grid A* discretization; narrower gaps than grid_step_m may be missed.",
          "Prioritized sequential routing (largest radius first); discrete-grid optimal per route, not globally continuous optimal.",
      ],
  )


def verify_clearance(payload: dict[str, Any]) -> dict[str, Any]:
  import edt_kernels  # type: ignore

  eps = nonnegative_float(payload.get("epsilon_geom_m", 1e-6), "epsilon_geom_m")
  clr = nonnegative_float(payload.get("clearance_m", 0.0), "clearance_m")
  primitives = list(payload.get("primitives") or [])
  verifier = edt_kernels.SpatialClashAndClearanceVerifier(epsilon_geom=eps)
  cert = verifier.verify(primitives, clearance=clr)
  return make_result(
      tool="geom_bim_kernel",
      op="verify_clearance",
      status=cert["status"],
      data=cert,
  )


SCHEMAS: dict[str, dict[str, Any]] = {
    "verify_clearance": {
        "description": "3D narrow-phase clash & clearance verification (OBB, capsule, cylinder, segment) with SAT overlap detection.",
        "input": {"primitives": "list of geometry dicts", "clearance_m": "float >= 0", "epsilon_geom_m": "optional float"},
        "output": "status=pass|fail|indeterminate, witnesses=[...]",
    },
    "route_3d": {
        "description": "Prioritized 3D orthogonal A* MEP/piping path router with bend penalty and automatic clash self-verification.",
        "input": {
            "bounds_lo_m": "[x,y,z]",
            "bounds_hi_m": "[x,y,z]",
            "grid_step_m": "float > 0",
            "obstacles": "list of obstacle primitives",
            "routes": [{"id": "str", "start_m": "[x,y,z]", "goal_m": "[x,y,z]", "radius_m": "float", "clearance_m": "float"}],
        },
        "output": "status=pass|fail|indeterminate, routes=[...], clash_witnesses_nonpass=[...]",
    },
}


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "verify_clearance":
      return verify_clearance(payload)
    if op == "route_3d":
      return route_3d(payload)
    raise ValueError(f"Unknown geom_bim_kernel op: {op}")
  except Exception as exc:
    return make_result(tool="geom_bim_kernel", op=op, status="fail", data={"error": str(exc)})
