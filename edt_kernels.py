"""edt_kernels.py — Python 3.12 standard-library verification & optimization kernels.

Public classes:
    DiscreteRiskBudgetOptimizer
    SpatialClashAndClearanceVerifier
    CFDMeshConvergenceCertifier
    SpreadsheetLineageAndDriftAuditor

Certificates contain JSON-compatible values. Use dumps_certificate() to
serialize with allow_nan=False.

Numerical certificates are conditional on the supplied geometry,
uncertainty bounds, convergence assumptions, and floating-point tolerance.
This module does not parse arbitrary IFC or DXF geometry: it operates on
explicitly extracted, supported primitives in their declared coordinate
systems.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
import itertools
import json
import math
import posixpath
import re
import statistics
from statistics import NormalDist
import xml.etree.ElementTree as ET
import zipfile

__all__ = [
    "DiscreteRiskBudgetOptimizer",
    "RiskEvaluation",
    "SpatialClashAndClearanceVerifier",
    "CFDMeshConvergenceCertifier",
    "SpreadsheetLineageAndDriftAuditor",
    "SpreadsheetFormulaEvaluator",
    "extract_ifc_primitives",
    "extract_dxf_primitives",
    "dumps_certificate",
]


def dumps_certificate(value, *, indent=2):
  return json.dumps(
      value,
      ensure_ascii=False,
      sort_keys=True,
      indent=indent,
      allow_nan=False,
  )


def _number(value, name="value"):
  if isinstance(value, bool):
    raise ValueError(f"{name} must be a finite real number")
  result = float(value)
  if not math.isfinite(result):
    raise ValueError(f"{name} must be finite")
  return result


def _nonnegative(value, name="value"):
  value = _number(value, name)
  if value < 0:
    raise ValueError(f"{name} must be nonnegative")
  return value


def _positive(value, name="value"):
  value = _number(value, name)
  if value <= 0:
    raise ValueError(f"{name} must be positive")
  return value


def _vector(values, length=None, name="vector"):
  result = tuple(_number(v, name) for v in values)
  if length is not None and len(result) != length:
    raise ValueError(f"{name} must have length {length}")
  return result


def _json_copy(value):
  return json.loads(dumps_certificate(value, indent=None))


def _dot(a, b):
  return math.fsum(x * y for x, y in zip(a, b))


def _add(a, b):
  return tuple(x + y for x, y in zip(a, b))


def _sub(a, b):
  return tuple(x - y for x, y in zip(a, b))


def _mul(a, scalar):
  return tuple(x * scalar for x in a)


def _norm(a):
  return math.sqrt(max(0.0, _dot(a, a)))


def _cross(a, b):
  return (
      a[1] * b[2] - a[2] * b[1],
      a[2] * b[0] - a[0] * b[2],
      a[0] * b[1] - a[1] * b[0],
  )


def _unit(a):
  length = _norm(a)
  if length == 0:
    raise ValueError("zero direction vector")
  return _mul(a, 1.0 / length)

from decimal import ROUND_HALF_UP as _ROUND_HALF_UP


def _excel_round(val, digits=0):
  d = Decimal(str(val))
  q = Decimal("1") if digits == 0 else Decimal(f"1e{-digits}")
  return float(d.quantize(q, rounding=_ROUND_HALF_UP))


def _student_t_inv_cdf_exact(prob, df):
  try:
    from edt_tools.math_core import student_t_inv_cdf
    return student_t_inv_cdf(prob, df)
  except Exception:
    pass
  # Self-contained fallback using regularized incomplete beta (Lentz) + bisection
  def _betacf(a, b, x):
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) >= 1e-300 else 1e-300)
    h = d
    for m in range(1, 250):
      m2 = 2 * m
      aa = m * (b - m) * x / ((qam + m2) * (a + m2))
      d = 1.0 / (1.0 + aa * d if abs(1.0 + aa * d) >= 1e-300 else 1e-300)
      c = 1.0 + aa / (c if abs(c) >= 1e-300 else 1e-300)
      h *= d * c
      aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
      d = 1.0 / (1.0 + aa * d if abs(1.0 + aa * d) >= 1e-300 else 1e-300)
      c = 1.0 + aa / (c if abs(c) >= 1e-300 else 1e-300)
      delta = d * c
      h *= delta
      if abs(delta - 1.0) < 3e-14:
        break
    return h

  def _cdf(t):
    if t == 0.0:
      return 0.5
    x = df / (df + t * t)
    a, b = 0.5 * df, 0.5
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    ib = bt * _betacf(a, b, x) / a if x < (a + 1.0) / (a + b + 2.0) else 1.0 - bt * _betacf(b, a, 1.0 - x) / b
    return 1.0 - 0.5 * ib if t > 0 else 0.5 * ib

  target = prob if prob > 0.5 else 1.0 - prob
  lo, hi = 0.0, 1.0
  while _cdf(hi) < target and hi < 1e7:
    hi *= 2.0
  for _ in range(100):
    mid = 0.5 * (lo + hi)
    if _cdf(mid) < target:
      lo = mid
    else:
      hi = mid
  val = 0.5 * (lo + hi)
  return val if prob > 0.5 else -val


def _orthonormal_basis_from_z(z_ax):
  z = _unit(z_ax)
  ref = (1.0, 0.0, 0.0) if abs(z[0]) < 0.9 else (0.0, 1.0, 0.0)
  x = _unit(_sub(ref, _mul(z, _dot(ref, z))))
  y = _unit(_cross(z, x))
  return x, y, z


# ---------------------------------------------------------------------------
# 1. Discrete robust-buffer optimization
# ---------------------------------------------------------------------------


class DiscreteRiskBudgetOptimizer:
  """Exhaustive finite-domain optimizer with 4-component additive error bounds."""

  COMPONENTS = ("num", "model", "extract", "quant")

  def __init__(
      self,
      candidates,
      cost,
      constraints,
      bounds,
      uncertainty,
      probability,
      gain,
      objective,
      deltas,
      *,
      buffer_multipliers=(1.0, 1.5, 2.0),
      risk_weights=None,
      max_buffer_budget=None,
      ids=None,
      max_configurations=100000,
  ):
    self.candidates = list(candidates)
    if not self.candidates:
      raise ValueError("candidates must not be empty")

    self.bounds = _vector(bounds, name="bounds")
    self.k = len(self.bounds)
    if self.k == 0:
      raise ValueError("at least one constraint is required")

    self.steps = _vector(deltas, self.k, "deltas")
    if any(v <= 0 for v in self.steps):
      raise ValueError("all deltas must be positive")

    self.weights = (
        (1.0,) * self.k
        if risk_weights is None
        else _vector(risk_weights, self.k, "risk_weights")
    )
    if any(v < 0 for v in self.weights):
      raise ValueError("risk_weights must be nonnegative")

    self.budget = (
        None
        if max_buffer_budget is None
        else _nonnegative(max_buffer_budget, "max_buffer_budget")
    )

    identifiers = (
        [str(i) for i in range(len(self.candidates))]
        if ids is None
        else [str(v) for v in ids]
    )
    if len(identifiers) != len(self.candidates):
      raise ValueError("ids length mismatch")
    if len(set(identifiers)) != len(identifiers):
      raise ValueError("candidate ids must be unique")

    raw_levels = list(buffer_multipliers)
    if not raw_levels:
      raise ValueError("buffer_multipliers must not be empty")

    if all(isinstance(v, (int, float, Decimal)) for v in raw_levels):
      raw_levels = [raw_levels] * self.k
    elif len(raw_levels) != self.k:
      raise ValueError("buffer_multipliers dimension mismatch")

    self.levels = []
    for values in raw_levels:
      levels = sorted(set(_number(v, "multiplier") for v in values))
      if not levels or any(v < 1 for v in levels):
        raise ValueError("buffer multipliers must be >= 1")
      self.levels.append(levels)

    self.max_configurations = int(max_configurations)
    if self.max_configurations < 1:
      raise ValueError("max_configurations must be positive")
    self.total_domain_cardinality = math.prod(len(v) for v in self.levels)

    self.rows = []
    envelope = [0.0] * self.k

    for index, x in enumerate(self.candidates):
      h = _vector(constraints(x), self.k, "constraints")
      u = uncertainty(x) if callable(uncertainty) else uncertainty
      if not isinstance(u, Mapping):
        raise ValueError("uncertainty must be a mapping")
      if set(u) != set(self.COMPONENTS):
        raise ValueError("uncertainty keys must be num, model, extract, quant")

      components = {}
      for key in self.COMPONENTS:
        values = _vector(u[key], self.k, key)
        if any(v < 0 for v in values):
          raise ValueError("uncertainty components must be >= 0")
        components[key] = values

      margin = tuple(
          math.fsum(components[key][j] for key in self.COMPONENTS)
          for j in range(self.k)
      )
      for j, value in enumerate(margin):
        envelope[j] = max(envelope[j], value)

      p = _number(probability(x), "probability")
      g = _number(gain(x), "gain")
      o = _number(objective(x), "objective")
      if any(not 0 <= v <= 1 for v in (p, g, o)):
        raise ValueError("p, G, and O_prime must lie in [0, 1]")

      self.rows.append({
          "index": index,
          "id": identifiers[index],
          "cost": _number(cost(x), "cost"),
          "h": h,
          "components": components,
          "margin": margin,
          "p": p,
          "G": g,
          "O_prime": o,
          "score": 0.4 * p + 0.6 * g * o,
      })

    self.margin = tuple(envelope)
    self.scales = tuple(
        max(abs(b), m, step, 1e-12)
        for b, m, step in zip(self.bounds, self.margin, self.steps)
    )

  def _row_buffer(self, row, delta):
    # Scale each candidate's own uncertainty margin by the active multiplier implied by delta
    return tuple(
        min(d, (d / env) * m) if env > 0.0 else d
        for d, env, m in zip(delta, self.margin, row["margin"])
    )

  def _feasible(self, delta):
    return [
        row
        for row in self.rows
        if all(
            h + rb <= b
            for h, rb, b in zip(row["h"], self._row_buffer(row, delta), self.bounds)
        )
    ]

  def _slack(self, row, delta):
    return tuple(
        b - h - rb
        for b, h, rb in zip(self.bounds, row["h"], self._row_buffer(row, delta))
    )

  def _clearance(self, row, delta):
    return min(
        value / scale
        for value, scale in zip(self._slack(row, delta), self.scales)
    )

  @staticmethod
  def _best(rows):
    return max(
        rows,
        key=lambda row: (row["score"], -row["cost"], -row["index"]),
    )

  def _portfolio(self, feasible, delta):
    clearances = {
        row["index"]: self._clearance(row, delta) for row in feasible
    }
    greatest = max(clearances.values())
    smallest = min(clearances.values())

    anchors = [
        row for row in feasible if clearances[row["index"]] == greatest
    ]
    boundaries = [
        row for row in feasible if clearances[row["index"]] == smallest
    ]

    pareto = []
    for a in feasible:
      dominated = False
      for b in feasible:
        weak = (
            b["cost"] <= a["cost"]
            and b["score"] >= a["score"]
            and clearances[b["index"]] >= clearances[a["index"]]
        )
        strict = (
            b["cost"] < a["cost"]
            or b["score"] > a["score"]
            or clearances[b["index"]] > clearances[a["index"]]
        )
        if weak and strict:
          dominated = True
          break
      if not dominated:
        pareto.append(a)

    roles = {
        "safe_anchor": self._best(anchors),
        "pareto_optimal": self._best(pareto),
        "tight_boundary": self._best(boundaries),
    }

    key = (
        math.fsum(row["score"] for row in roles.values()),
        math.fsum(d / s for d, s in zip(delta, self.scales)),
        greatest,
        -math.fsum(row["cost"] for row in roles.values()),
    )
    return roles, key, [row["id"] for row in pareto]

  def _candidate_multipliers(self):
    if self.total_domain_cardinality <= self.max_configurations:
      return itertools.product(*self.levels), "enumerated_discrete_buffer_domain"

    # Polynomial-time Lagrangian sensitivity-guided greedy & frontier expansion for large M_H
    base_mult = tuple(levels[0] for levels in self.levels)
    base_delta = tuple(m * a for m, a in zip(self.margin, base_mult))
    base_feas = self._feasible(base_delta)
    base_score = self._portfolio(base_feas, base_delta)[1][0] if base_feas else 0.0

    sens_scores = []
    for j in range(self.k):
      top_mult = self.levels[j][-1]
      probe_mult = list(base_mult)
      probe_mult[j] = top_mult
      probe_delta = tuple(m * a for m, a in zip(self.margin, probe_mult))
      probe_feas = self._feasible(probe_delta)
      if not probe_feas:
        # Tightening constraint j empties feasible set -> high sensitivity penalty
        sens_scores.append((-1e6, j))
      else:
        probe_score = self._portfolio(probe_feas, probe_delta)[1][0]
        dcost = self.weights[j] * max(probe_delta[j] - base_delta[j], 1e-12)
        sens_scores.append(((probe_score - base_score) / dcost + (probe_delta[j] / self.scales[j]), j))

    # Prioritize constraints that preserve feasibility while increasing normalized safety slack
    order = [j for _, j in sorted(sens_scores, key=lambda item: (-item[0], item[1]))]
    generated = []
    seen_mult = set()

    def push(m_tuple):
      if m_tuple in seen_mult or len(generated) >= self.max_configurations:
        return False
      seen_mult.add(m_tuple)
      generated.append(m_tuple)
      return True

    push(base_mult)
    # 1. Coordinate-wise excitations
    for j in order:
      for lvl in self.levels[j][1:]:
        cand = list(base_mult)
        cand[j] = lvl
        push(tuple(cand))

    # 2. Greedy cumulative margin allocation
    curr = list(base_mult)
    for j in order:
      for lvl in self.levels[j][1:]:
        prop = list(curr)
        prop[j] = lvl
        prop_delta = tuple(m * a for m, a in zip(self.margin, prop))
        if self.budget is not None and math.fsum(w * d for w, d in zip(self.weights, prop_delta)) > self.budget:
          continue
        if self._feasible(prop_delta):
          curr = prop
          push(tuple(curr))

    # 3. Breadth-first frontier expansion up to max_configurations
    frontier = [base_mult, tuple(curr)]
    while frontier and len(generated) < self.max_configurations:
      next_frontier = []
      for item in frontier:
        for j in order:
          cur_val = item[j]
          higher = [lvl for lvl in self.levels[j] if lvl > cur_val + 1e-12]
          if not higher:
            continue
          nxt = list(item)
          nxt[j] = higher[0]
          nxt_t = tuple(nxt)
          if push(nxt_t):
            next_frontier.append(nxt_t)
          if len(generated) >= self.max_configurations:
            break
        if len(generated) >= self.max_configurations:
          break
      frontier = next_frontier

    return generated, "lagrangian_greedy_frontier_domain"

  def optimize(self):
    best = None
    tested = 0
    nonempty = 0
    skipped_budget = 0
    seen = set()
    multiplier_iter, opt_scope = self._candidate_multipliers()

    for multipliers in multiplier_iter:
      delta = tuple(m * a for m, a in zip(self.margin, multipliers))
      if delta in seen:
        continue
      seen.add(delta)

      if self.budget is not None:
        used = math.fsum(w * d for w, d in zip(self.weights, delta))
        if used > self.budget:
          skipped_budget += 1
          continue

      tested += 1
      feasible = self._feasible(delta)
      if not feasible:
        continue
      nonempty += 1

      roles, key, pareto = self._portfolio(feasible, delta)
      if best is None or key > best["key"]:
        best = {
            "delta": delta,
            "feasible": feasible,
            "roles": roles,
            "key": key,
            "pareto": pareto,
        }

    common = {
        "certificate_type": "DiscreteRiskBudgetWitness",
        "schema_version": 1,
        "uncertainty_semantics": "deterministic_additive_error_bounds",
        "probability_semantics": "caller_supplied_not_inferred",
        "bounds": self.bounds,
        "uncertainty_envelope": self.margin,
        "configurations_tested": tested,
        "nonempty_configurations": nonempty,
        "configurations_skipped_budget": skipped_budget,
        "optimality_scope": "enumerated_candidates_and_buffer_grid",
    }

    if best is None:
      return {
          **common,
          "status": "infeasible",
          "portfolio": {},
          "delta_star": None,
          "sensitivities": [],
      }

    delta = best["delta"]
    baseline = min(
        best["feasible"], key=lambda row: (row["cost"], row["index"])
    )

    sensitivities = []
    for k, step in enumerate(self.steps):
      tightened = list(delta)
      tightened[k] += step
      feasible = self._feasible(tightened)

      item = {
          "constraint": k,
          "step": step,
          "base_cost": baseline["cost"],
          "base_minimizer_id": baseline["id"],
      }

      if not feasible:
        item.update({
            "status": "undefined_empty_tightened_feasible_set",
            "lambda_hat": None,
            "tightened_cost": None,
            "tightened_minimizer_id": None,
        })
      else:
        optimum = min(
            feasible, key=lambda row: (row["cost"], row["index"])
        )
        item.update({
            "status": "computed",
            "lambda_hat": (optimum["cost"] - baseline["cost"]) / step,
            "tightened_cost": optimum["cost"],
            "tightened_minimizer_id": optimum["id"],
        })
      sensitivities.append(item)

    portfolio = {}
    for role, row in best["roles"].items():
      portfolio[role] = {
          "candidate_id": row["id"],
          "candidate_index": row["index"],
          "cost": row["cost"],
          "constraints": row["h"],
          "uncertainty_components": row["components"],
          "candidate_margin": row["margin"],
          "buffer": delta,
          "residual_slack": self._slack(row, delta),
          "normalized_clearance": self._clearance(row, delta),
          "p": row["p"],
          "G": row["G"],
          "O_prime": row["O_prime"],
          "expected_score": row["score"],
          "robust_feasible": True,
      }

    chosen = [record["candidate_id"] for record in portfolio.values()]
    return {
        **common,
        "status": "optimal_on_enumerated_domain" if opt_scope == "enumerated_discrete_buffer_domain" else "optimal_on_lagrangian_frontier_domain",
        "delta_star": delta,
        "feasible_candidate_ids": [row["id"] for row in best["feasible"]],
        "pareto_candidate_ids": best["pareto"],
        "portfolio": portfolio,
        "unique_solution_count": len(set(chosen)),
        "role_overlap": len(set(chosen)) != len(chosen),
        "portfolio_role_score": best["key"][0],
        "sensitivities": sensitivities,
    }


# ---------------------------------------------------------------------------
# 2. Geometry and clearance
# ---------------------------------------------------------------------------


class SpatialClashAndClearanceVerifier:
  """3D narrow-phase spatial clearance and clash verifier."""

  UNIT_SCALE = {
      "mm": 0.001,
      "cm": 0.01,
      "m": 1.0,
      "ft": 0.3048,
      "in": 0.0254,
  }

  IDENTITY = (
      (1.0, 0.0, 0.0, 0.0),
      (0.0, 1.0, 0.0, 0.0),
      (0.0, 0.0, 1.0, 0.0),
      (0.0, 0.0, 0.0, 1.0),
  )

  def __init__(
      self,
      *,
      epsilon_geom=1e-6,
      numeric_tolerance=1e-9,
      max_iterations=256,
  ):
    self.epsilon = _nonnegative(epsilon_geom, "epsilon_geom")
    self.tolerance = _positive(numeric_tolerance, "numeric_tolerance")
    self.max_iterations = int(max_iterations)
    if self.max_iterations < 1:
      raise ValueError("max_iterations must be positive")

  @staticmethod
  def matrix(matrix):
    rows = tuple(_vector(row, 4, "matrix row") for row in matrix)
    if len(rows) != 4:
      raise ValueError("matrix must be 4x4")
    if any(
        abs(rows[3][j] - (1.0 if j == 3 else 0.0)) > 1e-12 for j in range(4)
    ):
      raise ValueError("matrix must be affine homogeneous")
    return rows

  @classmethod
  def compose(cls, parent, local):
    a, b = cls.matrix(parent), cls.matrix(local)
    return tuple(
        tuple(
            math.fsum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)
        )
        for i in range(4)
    )

  @classmethod
  def unit_scale(cls, unit):
    try:
      return cls.UNIT_SCALE[str(unit).lower()]
    except KeyError as exc:
      raise ValueError(f"unsupported unit: {unit}") from exc

  @staticmethod
  def _rotate(matrix, direction):
    return tuple(
        math.fsum(matrix[i][j] * direction[j] for j in range(3))
        for i in range(3)
    )

  @classmethod
  def _point(cls, matrix, point):
    return tuple(
        v + matrix[i][3] for i, v in enumerate(cls._rotate(matrix, point))
    )

  @staticmethod
  def _validate_axes(axes):
    if len(axes) != 3:
      raise ValueError("three axes required")
    for i in range(3):
      for j in range(3):
        target = 1.0 if i == j else 0.0
        if abs(_dot(axes[i], axes[j]) - target) > 1e-10:
          raise ValueError("axes must be orthonormal")

  def prepare(self, primitive):
    raw_kind = primitive.get("kind", primitive.get("type"))
    if raw_kind is None:
      raise KeyError("primitive requires 'kind' (or 'type')")
    kind = str(raw_kind).lower()
    if kind not in {"segment", "capsule", "cylinder", "obb"}:
      raise ValueError(f"unsupported primitive kind: {kind}")

    scale = self.unit_scale(primitive.get("unit", "m"))
    transform = self.matrix(primitive.get("transform", self.IDENTITY))
    columns = tuple(
        tuple(transform[i][j] for i in range(3)) for j in range(3)
    )
    self._validate_axes(columns)

    def point(value):
      return _mul(self._point(transform, _vector(value, 3)), scale)

    prim_id = primitive.get("id")
    if prim_id is None:
      prim_id = f"{kind}_{primitive.get('entity_id', id(primitive))}"
    result = {
        "id": str(prim_id),
        "kind": kind,
        "unit": "m",
    }

    if kind == "obb":
      axes = tuple(
          _vector(axis, 3)
          for axis in primitive.get(
              "axes", ((1, 0, 0), (0, 1, 0), (0, 0, 1))
          )
      )
      self._validate_axes(axes)
      result["center"] = point(primitive["center"])
      result["axes"] = tuple(self._rotate(transform, axis) for axis in axes)
      raw_half = (
          primitive["half_lengths"]
          if "half_lengths" in primitive
          else primitive["half_extents"]
      )
      half = _vector(raw_half, 3)
      if any(v < 0 for v in half):
        raise ValueError("half_lengths must be nonnegative")
      result["half_lengths"] = _mul(half, scale)
    else:
      if "a" in primitive or "p0" in primitive or "start" in primitive:
        raw_a = (
            primitive["a"]
            if "a" in primitive
            else primitive.get("p0", primitive.get("start"))
        )
        raw_b = (
            primitive["b"]
            if "b" in primitive
            else primitive.get("p1", primitive.get("end"))
        )
      elif "center" in primitive and "axis" in primitive and "half_length" in primitive:
        c_pt = _vector(primitive["center"], 3)
        ax_v = _unit(_vector(primitive["axis"], 3))
        hl = _nonnegative(primitive["half_length"], "half_length")
        raw_a = _sub(c_pt, _mul(ax_v, hl))
        raw_b = _add(c_pt, _mul(ax_v, hl))
      else:
        raise KeyError("segment/capsule/cylinder requires endpoints ('a','b' or 'p0','p1') or ('center','axis','half_length')")
      result["a"] = point(raw_a)
      result["b"] = point(raw_b)
      result["radius"] = (
          0.0
          if kind == "segment"
          else _nonnegative(primitive["radius"], "radius") * scale
      )
      if kind == "cylinder" and result["a"] == result["b"]:
        raise ValueError("flat cylinder requires a nonzero axis length")

    result["aabb"] = self._aabb(result)
    return result

  @staticmethod
  def _support(shape, direction):
    kind = shape["kind"]

    if kind == "obb":
      result = shape["center"]
      for axis, half in zip(shape["axes"], shape["half_lengths"]):
        sign = 1.0 if _dot(axis, direction) >= 0 else -1.0
        result = _add(result, _mul(axis, sign * half))
      return result

    a, b = shape["a"], shape["b"]
    result = a if _dot(a, direction) >= _dot(b, direction) else b

    if kind == "segment":
      return result

    radius = shape["radius"]
    if kind == "capsule":
      length = _norm(direction)
      if length == 0:
        return result
      return _add(result, _mul(direction, radius / length))

    axis = _unit(_sub(b, a))
    radial = _sub(direction, _mul(axis, _dot(direction, axis)))
    length = _norm(radial)
    if length == 0:
      return result
    return _add(result, _mul(radial, radius / length))

  @classmethod
  def _aabb(cls, shape):
    low, high = [], []
    for k in range(3):
      axis = tuple(1.0 if j == k else 0.0 for j in range(3))
      high.append(cls._support(shape, axis)[k])
      low.append(cls._support(shape, _mul(axis, -1.0))[k])
    return tuple(low), tuple(high)

  @staticmethod
  def _segment_box(a, b, box):
    center = box["center"]
    axes = box["axes"]
    half = box["half_lengths"]

    origin = tuple(_dot(_sub(a, center), u) for u in axes)
    direction = tuple(_dot(_sub(b, a), u) for u in axes)

    breaks = {0.0, 1.0}
    for o, d, h in zip(origin, direction, half):
      if d != 0:
        for boundary in (-h, h):
          t = (boundary - o) / d
          if 0 < t < 1:
            breaks.add(t)
    breaks = sorted(breaks)
    candidates = list(breaks)

    for left, right in zip(breaks, breaks[1:]):
      middle = (left + right) * 0.5
      aa = 0.0
      ab = 0.0
      for o, d, h in zip(origin, direction, half):
        value = o + middle * d
        if value < -h:
          aa += d * d
          ab += d * (o + h)
        elif value > h:
          aa += d * d
          ab += d * (o - h)
      if aa > 0:
        candidates.append(max(left, min(right, -ab / aa)))

    best = None
    for t in candidates:
      local = tuple(o + t * d for o, d in zip(origin, direction))
      clamped = tuple(max(-h, min(h, v)) for v, h in zip(local, half))
      distance_sq = math.fsum((v - q) ** 2 for v, q in zip(local, clamped))
      if best is None or distance_sq < best[0]:
        best = (distance_sq, t, clamped)

    segment_point = _add(a, _mul(_sub(b, a), best[1]))
    box_point = center
    for axis, coordinate in zip(axes, best[2]):
      box_point = _add(box_point, _mul(axis, coordinate))

    return math.sqrt(max(0.0, best[0])), segment_point, box_point

  @staticmethod
  def _solve(matrix, rhs):
    n = len(rhs)
    a = [list(row) + [rhs[i]] for i, row in enumerate(matrix)]
    scale = max((abs(v) for row in matrix for v in row), default=0)
    if scale == 0:
      return None

    for column in range(n):
      pivot = max(range(column, n), key=lambda i: abs(a[i][column]))
      if abs(a[pivot][column]) <= 1e-14 * scale:
        return None
      a[column], a[pivot] = a[pivot], a[column]
      divisor = a[column][column]
      for j in range(column, n + 1):
        a[column][j] /= divisor
      for i in range(n):
        if i == column:
          continue
        factor = a[i][column]
        for j in range(column, n + 1):
          a[i][j] -= factor * a[column][j]
    return [a[i][n] for i in range(n)]

  @classmethod
  def _closest_simplex(cls, vertices):
    best = None
    for size in range(1, min(4, len(vertices)) + 1):
      for indices in itertools.combinations(range(len(vertices)), size):
        points = [vertices[i][0] for i in indices]

        if size == 1:
          weights = [1.0]
        else:
          edges = [_sub(p, points[0]) for p in points[1:]]
          matrix = [[_dot(a, b) for b in edges] for a in edges]
          rhs = [-_dot(edge, points[0]) for edge in edges]
          solution = cls._solve(matrix, rhs)
          if solution is None:
            continue
          weights = [1.0 - math.fsum(solution)] + solution
          if min(weights) < -1e-12:
            continue
          weights = [max(0.0, v) for v in weights]
          total = math.fsum(weights)
          weights = [v / total for v in weights]

        point = tuple(
            math.fsum(w * p[j] for w, p in zip(weights, points))
            for j in range(3)
        )
        distance_sq = _dot(point, point)
        if best is None or distance_sq < best[0]:
          best = (distance_sq, indices, weights, point)

    indices, weights, point = best[1], best[2], best[3]
    retained = []
    retained_weights = []
    for index, weight in zip(indices, weights):
      if weight > 0:
        retained.append(vertices[index])
        retained_weights.append(weight)

    point_a = tuple(
        math.fsum(
            w * vertex[1][j] for w, vertex in zip(retained_weights, retained)
        )
        for j in range(3)
    )
    point_b = tuple(
        math.fsum(
            w * vertex[2][j] for w, vertex in zip(retained_weights, retained)
        )
        for j in range(3)
    )
    return retained, _sub(point_a, point_b), point_a, point_b

  def _gjk_distance(self, a, b):
    def support(direction):
      pa = self._support(a, direction)
      pb = self._support(b, _mul(direction, -1.0))
      return _sub(pa, pb), pa, pb

    initial = support((1.0, 0.0, 0.0))
    simplex = [initial]
    lower = 0.0
    reason = "iteration_limit"

    for iteration in range(1, self.max_iterations + 1):
      simplex, v, pa, pb = self._closest_simplex(simplex)
      upper = _norm(v)
      if upper <= self.tolerance:
        reason = "distance_tolerance"
        break

      vertex = support(_mul(v, -1.0))
      candidate_lower = _dot(v, vertex[0]) / upper
      lower = max(lower, candidate_lower, 0.0)
      lower = min(lower, upper)

      if upper - lower <= self.tolerance:
        reason = "distance_interval_converged"
        break

      if any(
          _norm(_sub(vertex[0], old[0])) <= self.tolerance * 0.01
          for old in simplex
      ):
        reason = "support_stagnation"
        break
      simplex.append(vertex)

    return {
        "method": "convex_support_distance",
        "lower": max(0.0, lower - self.tolerance),
        "upper": upper + self.tolerance,
        "point_a": pa,
        "point_b": pb,
        "iterations": iteration,
        "termination": reason,
    }

  def distance(self, a, b, *, prepared=False):
    if not prepared:
      a, b = self.prepare(a), self.prepare(b)

    reverse = False
    route, box = a, b
    if a["kind"] == "obb" and b["kind"] in {"segment", "capsule"}:
      route, box = b, a
      reverse = True

    if route["kind"] in {"segment", "capsule"} and box["kind"] == "obb":
      distance, pa, pb = self._segment_box(route["a"], route["b"], box)
      radius = route.get("radius", 0.0)
      if distance > radius:
        pa = _add(pa, _mul(_sub(pb, pa), radius / distance))
        distance -= radius
      else:
        distance = 0.0
        pa = pb

      if reverse:
        pa, pb = pb, pa

      return {
          "method": "analytic_piecewise_quadratic_segment_obb",
          "lower": max(0.0, distance - self.tolerance),
          "upper": distance + self.tolerance,
          "point_a": pa,
          "point_b": pb,
          "iterations": 0,
          "termination": "analytic_evaluation",
      }

    return self._gjk_distance(a, b)

  @staticmethod
  def _obb_overlap_sat(a, b, tol=1e-12):
    """Exact 15-axis Separating Axis Theorem overlap check for two OBBs."""
    t_vec = _sub(b["center"], a["center"])
    ax_a, ha = a["axes"], a["half_lengths"]
    ax_b, hb = b["axes"], b["half_lengths"]
    axes = list(ax_a) + list(ax_b)
    for ua in ax_a:
      for ub in ax_b:
        c = _cross(ua, ub)
        if _norm(c) > 1e-12:
          axes.append(_unit(c))
    for axis in axes:
      ra = math.fsum(ha[k] * abs(_dot(ax_a[k], axis)) for k in range(3))
      rb = math.fsum(hb[k] * abs(_dot(ax_b[k], axis)) for k in range(3))
      if abs(_dot(t_vec, axis)) > ra + rb + tol:
        return False
    return True

  @staticmethod
  def _expanded_overlap(a, b, pad):
    return all(
        a[0][k] - pad <= b[1][k] + pad and b[0][k] - pad <= a[1][k] + pad
        for k in range(3)
    )

  def verify(self, primitives, clearance=0.0):
    shapes = [self.prepare(value) for value in primitives]
    ids = [shape["id"] for shape in shapes]
    if len(set(ids)) != len(ids):
      raise ValueError("primitive ids must be unique")

    required = {}
    maximum = 0.0
    for i in range(len(shapes)):
      for j in range(i + 1, len(shapes)):
        value = (
            clearance(ids[i], ids[j]) if callable(clearance) else clearance
        )
        value = _nonnegative(value, "clearance")
        required[(i, j)] = value + self.epsilon
        maximum = max(maximum, value + self.epsilon)

    pad = 0.5 * maximum + self.tolerance
    order = sorted(
        range(len(shapes)),
        key=lambda i: (shapes[i]["aabb"][0][0], i),
    )
    active = []
    pairs = []

    for i in order:
      low_x = shapes[i]["aabb"][0][0] - pad
      active = [
          j for j in active if shapes[j]["aabb"][1][0] + pad >= low_x
      ]
      for j in active:
        if self._expanded_overlap(
            shapes[i]["aabb"], shapes[j]["aabb"], pad
        ):
          pairs.append(tuple(sorted((i, j))))
      active.append(i)

    witnesses = []
    for i, j in sorted(pairs):
      result = self.distance(shapes[i], shapes[j], prepared=True)
      threshold = required[(i, j)]

      overlapping = False
      if shapes[i]["kind"] == "obb" and shapes[j]["kind"] == "obb":
        overlapping = self._obb_overlap_sat(shapes[i], shapes[j], tol=self.tolerance)
      elif result["upper"] <= self.tolerance * 2.0 and result["lower"] <= 0.0:
        overlapping = True

      if overlapping:
        status = "fail"
      elif threshold == 0.0:
        status = "pass" if result["lower"] > 0.0 else "indeterminate"
      elif result["lower"] >= threshold:
        status = "pass"
      elif result["upper"] < threshold:
        status = "fail"
      else:
        status = "indeterminate"

      witnesses.append({
          "certificate_type": "ClashWitness",
          "object_a": ids[i],
          "object_b": ids[j],
          "status": status,
          "required_distance_m": threshold,
          "distance_lower_m": result["lower"],
          "distance_upper_m": result["upper"],
          "closest_point_a_m": result["point_a"],
          "closest_point_b_m": result["point_b"],
          "method": result["method"],
          "iterations": result["iterations"],
          "termination": result["termination"],
      })

    statuses = {w["status"] for w in witnesses}
    status = (
        "fail"
        if "fail" in statuses
        else "indeterminate"
        if "indeterminate" in statuses
        else "pass"
    )
    total = len(shapes) * (len(shapes) - 1) // 2

    return {
        "certificate_type": "SpatialClearanceCertificate",
        "schema_version": 1,
        "status": status,
        "unit": "m",
        "epsilon_geom_m": self.epsilon,
        "numeric_tolerance_m": self.tolerance,
        "numerical_assurance": "floating_point_with_declared_error_allowance",
        "object_count": len(shapes),
        "pair_count": total,
        "narrow_phase_count": len(pairs),
        "broad_phase_separated_count": total - len(pairs),
        "broad_phase": "expanded_aabb_sweep_and_prune",
        "broad_phase_expansion_m": pad,
        "witnesses": witnesses,
    }


# ---------------------------------------------------------------------------
# 3. CFD mesh, conservation and LES diagnostics
# ---------------------------------------------------------------------------


class CFDMeshConvergenceCertifier:
  """Richardson extrapolation, GCI, conservation, and LES stationarity certifier."""

  def __init__(
      self,
      *,
      order_tolerance=1e-10,
      max_iterations=300,
      max_order=50.0,
      asymptotic_tolerance=0.1,
  ):
    self.order_tolerance = _positive(order_tolerance)
    self.max_iterations = int(max_iterations)
    self.max_order = _positive(max_order)
    self.asymptotic_tolerance = _nonnegative(asymptotic_tolerance)
    if self.max_iterations < 1:
      raise ValueError("max_iterations must be positive")

  @staticmethod
  def _log_exp_minus_sign(value, sign):
    if sign == 1:
      if value <= 0:
        raise ValueError("positive exponent required")
      if value > 50:
        return value + math.log1p(-math.exp(-value))
      return math.log(math.expm1(value))
    if value > 50:
      return value + math.log1p(math.exp(-value))
    return math.log1p(math.exp(value))

  def _apparent_order(self, ratio, r21, r32, sign):
    a, b = math.log(r21), math.log(r32)
    target = math.log(ratio)

    def update(p):
      q = self._log_exp_minus_sign(p * a, sign) - self._log_exp_minus_sign(
          p * b, sign
      )
      return (target + q) / a

    def residual(p):
      return p - update(p)

    if abs(a - b) <= 1e-13 * max(a, b):
      p = target / a
      if p <= 0 or p > self.max_order:
        return None, "nonpositive_or_out_of_range_order", 0
      return p, "equal_ratio_closed_form", 0

    p = min(self.max_order, max(0.1, abs(target / a)))
    for iteration in range(1, self.max_iterations + 1):
      next_p = update(p)
      if not math.isfinite(next_p) or not 0 < next_p <= self.max_order:
        break
      damped = 0.5 * (p + next_p)
      if (
          abs(damped - p) <= self.order_tolerance * max(1.0, p)
          and abs(residual(damped)) <= self.order_tolerance
      ):
        return damped, "damped_fixed_point", iteration
      p = damped

    minimum = 1e-8
    points = [
        minimum * (self.max_order / minimum) ** (i / 512) for i in range(513)
    ]
    roots = []
    left = points[0]
    fl = residual(left)

    for right in points[1:]:
      fr = residual(right)
      if fl == 0:
        roots.append(left)
      elif fl * fr < 0:
        lo, hi = left, right
        flo = fl
        for unused in range(self.max_iterations):
          mid = (lo + hi) * 0.5
          fm = residual(mid)
          if abs(fm) <= self.order_tolerance:
            lo = hi = mid
            break
          if flo * fm <= 0:
            hi = mid
          else:
            lo, flo = mid, fm
        roots.append((lo + hi) * 0.5)
      left, fl = right, fr

    if fl == 0:
      roots.append(points[-1])

    unique = []
    for root in roots:
      if not unique or abs(root - unique[-1]) > 1e-6:
        unique.append(root)

    if len(unique) != 1:
      return (
          None,
          (
              "no_positive_order_root"
              if not unique
              else "multiple_positive_order_roots"
          ),
          self.max_iterations,
      )
    return unique[0], "bracketed_fallback", self.max_iterations

  def certify_mesh(
      self,
      values,
      *,
      h=None,
      ratios=None,
      assumed_order=None,
      safety_factor=None,
  ):
    q = _vector(values, name="values")
    if len(q) not in (2, 3):
      raise ValueError("exactly two or three grid values required")
    if (h is None) == (ratios is None):
      raise ValueError("provide exactly one of h or ratios")

    if h is not None:
      sizes = _vector(h, len(q), "h")
      if any(v <= 0 for v in sizes):
        raise ValueError("h must be positive")
      ratios = tuple(sizes[i + 1] / sizes[i] for i in range(len(q) - 1))
    else:
      sizes = None
      ratios = _vector(ratios, len(q) - 1, "ratios")

    if any(r <= 1 for r in ratios):
      raise ValueError("refinement ratios must exceed one")

    r21 = ratios[0]
    e21 = q[1] - q[0]
    result = {
        "certificate_type": "CFDMeshConvergenceWitness",
        "schema_version": 1,
        "grid_order": "fine_to_coarse",
        "values": q,
        "h": sizes,
        "ratios": ratios,
        "p": None,
        "Q_ext": None,
        "GCI21": None,
        "GCI32": None,
        "GCI_units": "fraction_not_percent",
        "asymptotic_ratio": None,
        "asymptotic_ratio_common_reference": None,
        "asymptotic_pass": None,
    }

    factor = _positive(
        safety_factor
        if safety_factor is not None
        else (1.25 if len(q) == 3 else 3.0),
        "safety_factor",
    )
    result["safety_factor"] = factor

    if e21 == 0:
      result["status"] = "indeterminate_zero_fine_grid_difference"
      return result

    monotonic = True
    if len(q) == 2:
      if assumed_order is None:
        raise ValueError("two grids require assumed_order")
      p = _positive(assumed_order, "assumed_order")
      method = "caller_assumed_order"
      iterations = 0
    else:
      e32 = q[2] - q[1]
      if e32 == 0:
        result["status"] = "indeterminate_zero_coarse_grid_difference"
        return result

      sign = 1 if e32 * e21 > 0 else -1
      monotonic = sign == 1
      p, method, iterations = self._apparent_order(
          abs(e32 / e21), r21, ratios[1], sign
      )
      result["sequence"] = "monotonic" if monotonic else "oscillatory"
      if p is None:
        result.update({
            "status": "indeterminate_order",
            "order_method": method,
            "order_iterations": iterations,
        })
        return result

    try:
      denominator21 = math.expm1(p * math.log(r21))
      refinement_power = denominator21 + 1.0
    except OverflowError:
      result["status"] = "indeterminate_numeric_overflow"
      return result

    if denominator21 <= 0:
      result["status"] = "indeterminate_order"
      return result

    absolute21 = factor * abs(e21) / denominator21
    extrapolated = q[0] - e21 / denominator21
    relative21 = absolute21 / abs(q[0]) if q[0] != 0 else None

    result.update({
        "p": p,
        "Q_ext": extrapolated,
        "order_method": method,
        "order_iterations": iterations,
        "GCI21": relative21,
        "GCI21_absolute": absolute21,
        "richardson_assumption_validated": False,
        "status": (
            "conditional_two_grid_estimate"
            if len(q) == 2
            else "conditional_monotonic_estimate"
            if monotonic
            else "oscillatory_not_asymptotically_certified"
        ),
    })

    if len(q) == 3:
      try:
        denominator32 = math.expm1(p * math.log(ratios[1]))
      except OverflowError:
        result["status"] = "indeterminate_numeric_overflow"
        return result

      absolute32 = factor * abs(q[2] - q[1]) / denominator32
      relative32 = absolute32 / abs(q[1]) if q[1] != 0 else None
      common_ratio = absolute32 / (refinement_power * absolute21)
      raw_ratio = (
          relative32 / (refinement_power * relative21)
          if relative21 not in (None, 0) and relative32 is not None
          else None
      )
      result.update({
          "GCI32": relative32,
          "GCI32_absolute": absolute32,
          "asymptotic_ratio": raw_ratio,
          "asymptotic_ratio_common_reference": common_ratio,
          "asymptotic_pass": (
              monotonic
              and abs(common_ratio - 1.0) <= self.asymptotic_tolerance
          ),
          "asymptotic_tolerance": self.asymptotic_tolerance,
          "asymptotic_diagnostic_warning": (
              "three-grid fitted order makes this ratio partly "
              "model-internal; it is not independent validation"
          ),
      })

    return result

  @staticmethod
  def conservation(
      inflow,
      outflow,
      *,
      source=0.0,
      accumulation=0.0,
      normalization=None,
      tolerance=0.01,
      quantity="mass",
  ):
    incoming = _number(inflow, "inflow")
    outgoing = _number(outflow, "outflow")
    source = _number(source, "source")
    accumulation = _number(accumulation, "accumulation")
    tolerance = _nonnegative(tolerance, "tolerance")

    residual = incoming + source - outgoing - accumulation
    scale = (
        max(abs(incoming), abs(outgoing), abs(source), abs(accumulation))
        if normalization is None
        else _positive(normalization, "normalization")
    )

    relative = (
        abs(residual) / scale
        if scale > 0
        else 0.0
        if residual == 0
        else None
    )
    return {
        "certificate_type": "ConservationWitness",
        "quantity": str(quantity),
        "residual": residual,
        "normalization": scale,
        "relative_imbalance": relative,
        "tolerance": tolerance,
        "status": (
            "pass" if relative is not None and relative <= tolerance else "fail"
        ),
    }

  @staticmethod
  def les_stationarity(
      series,
      *,
      times=None,
      burn_in=0,
      blocks=10,
      alpha=0.05,
      relative_drift_tolerance=0.05,
      absolute_drift_tolerance=0.0,
  ):
    values = _vector(series, name="series")
    burn_in = int(burn_in)
    blocks = int(blocks)
    alpha = _number(alpha, "alpha")
    relative_drift_tolerance = _nonnegative(relative_drift_tolerance)
    absolute_drift_tolerance = _nonnegative(absolute_drift_tolerance)

    if not 0 < alpha < 1:
      raise ValueError("alpha must lie in (0, 1)")
    if not 0 <= burn_in < len(values):
      raise ValueError("invalid burn_in")
    if blocks < 4:
      raise ValueError("at least four blocks required")

    if times is not None:
      t = _vector(times, len(values), "times")
      intervals = [b - a for a, b in zip(t, t[1:])]
      if any(v <= 0 for v in intervals):
        raise ValueError("times must be strictly increasing")
      mean_step = statistics.fmean(intervals)
      if any(abs(v - mean_step) > 1e-6 * mean_step for v in intervals):
        raise ValueError("LES diagnostics require uniform sampling")

    data = values[burn_in:]
    n = len(data)
    if n < max(40, 4 * blocks):
      return {
          "certificate_type": "LESStationarityWitness",
          "status": "insufficient_data",
          "sample_count": n,
          "required_sample_count": max(40, 4 * blocks),
      }

    batch_size = n // blocks
    used = batch_size * blocks
    data = data[:used]
    means = [
        statistics.fmean(data[i * batch_size : (i + 1) * batch_size])
        for i in range(blocks)
    ]

    mean = statistics.fmean(data)
    variance = statistics.pvariance(data)
    centered = [v - mean for v in data]

    correlations = []
    if variance > 0:
      for lag in range(1, min(used // 4, 1000) + 1):
        covariance = (
            math.fsum(
                centered[i] * centered[i + lag] for i in range(used - lag)
            )
            / used
        )
        correlations.append(covariance / variance)

    positive_sum = 0.0
    for i in range(0, len(correlations) - 1, 2):
      pair = correlations[i] + correlations[i + 1]
      if pair <= 0:
        break
      positive_sum += pair

    tau = max(1.0, 1.0 + 2.0 * positive_sum)
    effective_n = min(float(used), used / tau)

    split = blocks // 2
    first, second = means[:split], means[split:]
    shift = statistics.fmean(second) - statistics.fmean(first)
    shift_se = math.sqrt(
        statistics.variance(first) / len(first)
        + statistics.variance(second) / len(second)
    )

    xmean = (blocks - 1) * 0.5
    ymean = statistics.fmean(means)
    sxx = math.fsum((i - xmean) ** 2 for i in range(blocks))
    slope = (
        math.fsum(
            (i - xmean) * (value - ymean) for i, value in enumerate(means)
        )
        / sxx
    )
    residual_ss = math.fsum(
        (value - ymean - slope * (i - xmean)) ** 2
        for i, value in enumerate(means)
    )
    slope_se = math.sqrt(max(0.0, residual_ss / (blocks - 2) / sxx))

    df_t = max(1, blocks - 2)
    critical = _student_t_inv_cdf_exact(1.0 - alpha / 4.0, float(df_t))

    def rejected(effect, standard_error):
      if standard_error == 0:
        return effect != 0
      return abs(effect) > critical * standard_error

    shift_reject = rejected(shift, shift_se)
    trend_reject = rejected(slope, slope_se)
    endpoint_drift = abs(slope) * (blocks - 1)
    practical_limit = absolute_drift_tolerance + relative_drift_tolerance * max(
        abs(mean), math.sqrt(variance)
    )
    practical_reject = max(abs(shift), endpoint_drift) > practical_limit

    batch_variance = statistics.pvariance(means)
    if batch_variance > 0:
      lag1 = (
          math.fsum(
              (means[i] - ymean) * (means[i + 1] - ymean)
              for i in range(blocks - 1)
          )
          / (blocks * batch_variance)
      )
    else:
      lag1 = 0.0

    correlation_warning = abs(lag1) > 2.0 / math.sqrt(blocks)
    evidence = shift_reject or trend_reject or practical_reject

    return {
        "certificate_type": "LESStationarityWitness",
        "status": (
            "nonstationarity_detected"
            if evidence
            else "inconclusive_correlated_batches"
            if correlation_warning
            else "no_nonstationarity_detected"
        ),
        "stationarity_proven": False,
        "burn_in": burn_in,
        "sample_count_used": used,
        "sample_count_discarded_at_end": n - used,
        "block_count": blocks,
        "block_size": batch_size,
        "block_means": means,
        "mean": mean,
        "standard_deviation": math.sqrt(variance),
        "integrated_autocorrelation_time_samples": tau,
        "effective_sample_size": effective_n,
        "mean_standard_error": math.sqrt(variance / effective_n),
        "half_shift": shift,
        "half_shift_standard_error": shift_se,
        "slope_per_block": slope,
        "slope_standard_error": slope_se,
        "endpoint_drift": endpoint_drift,
        "practical_drift_limit": practical_limit,
        "shift_test_reject": shift_reject,
        "trend_test_reject": trend_reject,
        "practical_drift_reject": practical_reject,
        "batch_lag1_correlation": lag1,
        "correlated_batches_warning": correlation_warning,
        "familywise_alpha": alpha,
        "test_distribution": "student_t_exact",
    }


# ---------------------------------------------------------------------------
# 4. XLSX formula parser and auditor
# ---------------------------------------------------------------------------


class _FormulaUnsupported(Exception):
  pass


class _FormulaError(Exception):
  pass


_CELL_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]*)$")
_REFERENCE_RE = re.compile(
    r"(?:(?:'(?P<quoted>(?:[^']|'')+)'|"
    r"(?P<sheet>[A-Za-z_\\][A-Za-z0-9_.\\]*))!)?"
    r"(?P<first>\$?[A-Za-z]{1,3}\$?[1-9][0-9]*)"
    r"(?::(?P<last>\$?[A-Za-z]{1,3}\$?[1-9][0-9]*))?"
)
_NUMBER_RE = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?")
_NAME_RE = re.compile(r"[A-Za-z_\\][A-Za-z0-9_.\\]*")


def _column_number(text):
  result = 0
  for character in text.upper():
    result = result * 26 + ord(character) - ord("A") + 1
  return result


def _column_name(number):
  result = ""
  while number:
    number, remainder = divmod(number - 1, 26)
    result = chr(ord("A") + remainder) + result
  return result


def _cell_parts(address):
  match = _CELL_RE.fullmatch(address)
  if match is None:
    raise _FormulaUnsupported(f"invalid cell reference: {address}")
  absolute_column, column, absolute_row, row = match.groups()
  c, r = _column_number(column), int(row)
  if not 1 <= c <= 16384 or not 1 <= r <= 1048576:
    raise _FormulaError("#REF!")
  return c, r, bool(absolute_column), bool(absolute_row)


def _canonical_cell(address):
  c, r, unused_c, unused_r = _cell_parts(address)
  return f"{_column_name(c)}{r}"


def _reference_token(match):
  sheet = match.group("quoted")
  if sheet is not None:
    sheet = sheet.replace("''", "'")
  else:
    sheet = match.group("sheet")
  return (
      sheet,
      match.group("first"),
      match.group("last") or match.group("first"),
  )


def _tokenize_formula(formula):
  text = formula[1:] if formula.startswith("=") else formula
  tokens = []
  i = 0

  while i < len(text):
    char = text[i]
    if char.isspace():
      start = i
      while i < len(text) and text[i].isspace():
        i += 1
      tokens.append(("space", text[start:i]))
      continue

    if char == '"':
      i += 1
      value = ""
      while i < len(text):
        if text[i] == '"':
          if i + 1 < len(text) and text[i + 1] == '"':
            value += '"'
            i += 2
            continue
          i += 1
          break
        value += text[i]
        i += 1
      else:
        raise _FormulaUnsupported("unterminated string")
      tokens.append(("string", value))
      continue

    match = _REFERENCE_RE.match(text, i)
    if match:
      end = match.end()
      following = text[end : end + 1]
      tail = text[end:].lstrip()
      valid_boundary = not following or not (
          following.isalnum() or following in "_."
      )
      is_function = tail.startswith("(") and "!" not in match.group(0)
      if valid_boundary and not is_function:
        _cell_parts(match.group("first"))
        if match.group("last"):
          _cell_parts(match.group("last"))
        tokens.append(("ref", _reference_token(match)))
        i = end
        continue

    match = _NUMBER_RE.match(text, i)
    if match:
      number = float(match.group(0))
      if not math.isfinite(number):
        raise _FormulaUnsupported("nonfinite numeric literal")
      tokens.append(("number", number))
      i = match.end()
      continue

    match = _NAME_RE.match(text, i)
    if match:
      tokens.append(("name", match.group(0)))
      i = match.end()
      continue

    pair = text[i : i + 2]
    if pair in ("<=", ">=", "<>"):
      tokens.append(("op", pair))
      i += 2
      continue
    if char in "+-*/^%=<>()!,:&":
      tokens.append(("op", char))
      i += 1
      continue

    raise _FormulaUnsupported(f"unsupported token near {text[i:i+24]!r}")

  filtered = []
  for index, token in enumerate(tokens):
    if token[0] != "space":
      filtered.append(token)
      continue
    previous = next(
        (
            tokens[j]
            for j in range(index - 1, -1, -1)
            if tokens[j][0] != "space"
        ),
        None,
    )
    following = next(
        (
            tokens[j]
            for j in range(index + 1, len(tokens))
            if tokens[j][0] != "space"
        ),
        None,
    )
    if (
        previous is not None
        and following is not None
        and (previous[0] in {"ref", "name"} or previous == ("op", ")"))
        and (following[0] in {"ref", "name"})
    ):
      raise _FormulaUnsupported("reference intersection unsupported")

  filtered.append(("end", None))
  return filtered


class _FormulaParser:
  PRECEDENCE = {
      "=": 1,
      "<>": 1,
      "<": 1,
      ">": 1,
      "<=": 1,
      ">=": 1,
      "&": 2,
      "+": 3,
      "-": 3,
      "*": 4,
      "/": 4,
      "^": 5,
  }

  def __init__(self, text):
    self.tokens = _tokenize_formula(text)
    self.position = 0

  def peek(self):
    return self.tokens[self.position]

  def pop(self):
    token = self.peek()
    self.position += 1
    return token

  def expect(self, symbol):
    if self.pop() != ("op", symbol):
      raise _FormulaUnsupported(f"expected {symbol}")

  def parse(self):
    result = self.expression(0)
    if self.peek()[0] != "end":
      raise _FormulaUnsupported("unsupported trailing formula syntax")
    return result

  def expression(self, minimum):
    token = self.pop()
    kind, value = token

    if kind in {"number", "string"}:
      left = (kind, value)
    elif kind == "ref":
      left = ("ref", value)
    elif kind == "name":
      if self.peek() == ("op", "("):
        self.pop()
        arguments = []
        if self.peek() != ("op", ")"):
          while True:
            arguments.append(self.expression(0))
            if self.peek() != ("op", ","):
              break
            self.pop()
        self.expect(")")
        left = ("call", value.upper(), arguments)
      elif value.upper() in {"TRUE", "FALSE"}:
        left = ("bool", value.upper() == "TRUE")
      else:
        left = ("name", value)
    elif token in (("op", "+"), ("op", "-")):
      left = ("unary", value, self.expression(6))
    elif token == ("op", "("):
      left = self.expression(0)
      self.expect(")")
    else:
      raise _FormulaUnsupported("unsupported expression")

    while True:
      kind, value = self.peek()
      if kind == "op" and value == "%":
        if 7 < minimum:
          break
        self.pop()
        left = ("percent", left)
        continue

      precedence = self.PRECEDENCE.get(value) if kind == "op" else None
      if precedence is None or precedence < minimum:
        break
      self.pop()
      right = self.expression(precedence + 1)
      left = ("binary", value, left, right)

    return left


class SpreadsheetLineageAndDriftAuditor:
  """XML-only XLSX lineage and cached-value drift auditor."""

  NS = {
      "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
  }
  REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
  SUPPORTED_FUNCTIONS = {
      "SUM",
      "AVERAGE",
      "MIN",
      "MAX",
      "COUNT",
      "ABS",
      "SQRT",
      "IF",
      "IFERROR",
      "ROUND",
      "LN",
      "LOG",
      "LOG10",
      "EXP",
      "SIN",
      "COS",
      "TAN",
      "PI",
      "ATAN2",
      "DEGREES",
      "RADIANS",
      "INDEX",
      "MATCH",
      "VLOOKUP",
      "XLOOKUP",
      "SUMIF",
      "SUMIFS",
      "COUNTIF",
      "COUNTIFS",
      "NPV",
      "IRR",
      "ROUNDUP",
      "ROUNDDOWN",
      "INT",
      "MOD",
      "POWER",
      "AND",
      "OR",
      "NOT",
      "SUMPRODUCT",
  }
  VOLATILE_FUNCTIONS = {
      "NOW",
      "TODAY",
      "RAND",
      "RANDBETWEEN",
      "OFFSET",
      "INDIRECT",
      "CELL",
      "INFO",
  }

  def __init__(
      self,
      *,
      max_xml_bytes=32 * 1024 * 1024,
      max_total_uncompressed_bytes=256 * 1024 * 1024,
      max_range_cells=100000,
      absolute_tolerance=1e-9,
      relative_tolerance=1e-9,
  ):
    self.max_xml_bytes = int(max_xml_bytes)
    self.max_total_bytes = int(max_total_uncompressed_bytes)
    self.max_range_cells = int(max_range_cells)
    self.abs_tol = _nonnegative(absolute_tolerance)
    self.rel_tol = _nonnegative(relative_tolerance)
    if (
        min(self.max_xml_bytes, self.max_total_bytes, self.max_range_cells)
        <= 0
    ):
      raise ValueError("resource limits must be positive")
    self._reset()

  def _reset(self):
    self.cells = {}
    self.sheets = []
    self.sheet_lookup = {}
    self.names = {}
    self.name_records = []
    self.asts = {}
    self.ast_errors = {}
    self.memo = {}
    self.active = set()
    self.issues = []

  def _xml(self, archive, path):
    info = archive.getinfo(path)
    if info.file_size > self.max_xml_bytes:
      raise ValueError(f"XML part exceeds limit: {path}")
    data = archive.read(path)
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
      raise ValueError("DTD/entity declarations are not accepted")
    return ET.fromstring(data)

  @staticmethod
  def _target(base, target):
    if "\\" in target:
      raise ValueError("invalid OPC relationship target")
    if target.startswith("/"):
      normalized = posixpath.normpath(target.lstrip("/"))
    else:
      normalized = posixpath.normpath(
          posixpath.join(posixpath.dirname(base), target)
      )
    if normalized == ".." or normalized.startswith("../"):
      raise ValueError("relationship escapes package")
    return normalized

  @staticmethod
  def _rich_text(element):
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    pieces = []
    direct = element.find(namespace + "t")
    if direct is not None:
      pieces.append(direct.text or "")
    for run in element.findall(namespace + "r"):
      node = run.find(namespace + "t")
      if node is not None:
        pieces.append(node.text or "")
    return "".join(pieces)

  def _cached(self, cell, shared_strings):
    value = cell.find("s:v", self.NS)
    kind = cell.get("t", "n")
    if kind == "inlineStr":
      inline = cell.find("s:is", self.NS)
      return (
          self._rich_text(inline) if inline is not None else "",
          inline is not None,
          kind,
      )
    if value is None or value.text is None:
      return None, False, kind
    text = value.text

    if kind == "s":
      index = int(text)
      if not 0 <= index < len(shared_strings):
        raise ValueError("invalid shared string index")
      return shared_strings[index], True, kind
    if kind == "b":
      if text not in {"0", "1"}:
        raise ValueError("invalid boolean cache")
      return text == "1", True, kind
    if kind in {"str", "e", "d"}:
      return text, True, kind
    return _number(text, "cell value"), True, kind

  @staticmethod
  def _translate_shared(formula, origin, destination):
    oc, orow, unused_c, unused_r = _cell_parts(origin)
    dc, drow, unused_c, unused_r = _cell_parts(destination)
    column_shift, row_shift = dc - oc, drow - orow

    def move(address):
      column, row, absolute_column, absolute_row = _cell_parts(address)
      if not absolute_column:
        column += column_shift
      if not absolute_row:
        row += row_shift
      if not 1 <= column <= 16384 or not 1 <= row <= 1048576:
        raise _FormulaError("#REF!")
      return (
          ("$" if absolute_column else "")
          + _column_name(column)
          + ("$" if absolute_row else "")
          + str(row)
      )

    tokens = _tokenize_formula(formula)
    pieces = []
    for kind, value in tokens:
      if kind == "end":
        break
      if kind == "ref":
        sheet, first, last = value
        prefix = (
            "'" + sheet.replace("'", "''") + "'!"
            if sheet is not None
            else ""
        )
        text = prefix + move(first)
        if first != last:
          text += ":" + move(last)
        pieces.append(text)
      elif kind == "string":
        pieces.append('"' + value.replace('"', '""') + '"')
      elif kind == "number":
        pieces.append(repr(value))
      else:
        pieces.append(str(value))
    return "".join(pieces)

  def _sheet(self, name):
    actual = self.sheet_lookup.get(name.casefold())
    if actual is None:
      raise _FormulaError(f"missing sheet: {name}")
    return actual

  def _range_keys(self, reference, current_sheet):
    sheet, first, last = reference
    sheet = current_sheet if sheet is None else self._sheet(sheet)
    c1, r1, unused_c, unused_r = _cell_parts(first)
    c2, r2, unused_c, unused_r = _cell_parts(last)
    lo_c, hi_c = sorted((c1, c2))
    lo_r, hi_r = sorted((r1, r2))
    count = (hi_c - lo_c + 1) * (hi_r - lo_r + 1)
    if count > self.max_range_cells:
      raise _FormulaUnsupported("range expansion limit exceeded")
    return [
        (sheet, f"{_column_name(c)}{r}")
        for r in range(lo_r, hi_r + 1)
        for c in range(lo_c, hi_c + 1)
    ]

  def _name_record(self, name, sheet):
    local = self.names.get((sheet.casefold(), name.casefold()))
    global_record = self.names.get((None, name.casefold()))
    record = local if local is not None else global_record
    if record is None:
      raise _FormulaError(f"unknown name: {name}")
    return record

  def _parse_name(self, record):
    if "ast" not in record and "parse_error" not in record:
      try:
        record["ast"] = _FormulaParser(record["formula"]).parse()
      except (_FormulaUnsupported, _FormulaError, RecursionError) as exc:
        record["parse_error"] = str(exc)
    if "parse_error" in record:
      raise _FormulaUnsupported(record["parse_error"])
    return record["ast"]

  def _dependencies(self, ast, sheet, name_stack=None):
    name_stack = set() if name_stack is None else name_stack
    kind = ast[0]
    if kind == "ref":
      return set(self._range_keys(ast[1], sheet))
    if kind == "name":
      record = self._name_record(ast[1], sheet)
      identity = record["identity"]
      if identity in name_stack:
        raise _FormulaError("cyclic named range")
      return self._dependencies(
          self._parse_name(record),
          record["scope"] or sheet,
          name_stack | {identity},
      )
    if kind in {"number", "string", "bool"}:
      return set()
    if kind == "unary":
      return self._dependencies(ast[2], sheet, name_stack)
    if kind == "percent":
      return self._dependencies(ast[1], sheet, name_stack)
    if kind == "binary":
      return self._dependencies(ast[2], sheet, name_stack) | self._dependencies(
          ast[3], sheet, name_stack
      )
    if kind == "call":
      if ast[1] in {"INDIRECT", "OFFSET"}:
        raise _FormulaUnsupported("dynamic dependency")
      result = set()
      for argument in ast[2]:
        result |= self._dependencies(argument, sheet, name_stack)
      return result
    raise _FormulaUnsupported("unknown AST node")

  @staticmethod
  def _scalar(value):
    if isinstance(value, list):
      if len(value) != 1:
        raise _FormulaUnsupported(
            "implicit intersection/array arithmetic unsupported"
        )
      return value[0]
    return value

  @classmethod
  def _numeric(cls, value):
    value = cls._scalar(value)
    if value is None:
      return 0.0
    if isinstance(value, bool):
      return float(value)
    if not isinstance(value, (float, int)):
      raise _FormulaUnsupported("text-to-number coercion unsupported")
    return float(value)

  def _evaluate_cell(self, key):
    if key in self.memo:
      return self.memo[key]
    if key in self.active:
      raise _FormulaError("circular cell dependency")

    record = self.cells.get(key)
    if record is None:
      return None
    if record["formula"] is None:
      if record["value_type"] == "e":
        raise _FormulaError(str(record["cached_value"]))
      return record["cached_value"]

    if key in self.ast_errors:
      raise _FormulaUnsupported(self.ast_errors[key])

    self.active.add(key)
    try:
      result = self._evaluate(self.asts[key], key[0], set())
      result = self._scalar(result)
      if isinstance(result, float) and not math.isfinite(result):
        raise _FormulaError("nonfinite formula result")
      if result is None:
        result = 0.0
      self.memo[key] = result
      return result
    finally:
      self.active.remove(key)

  def _evaluate(self, ast, sheet, names_active):
    kind = ast[0]
    if kind in {"number", "string", "bool"}:
      return ast[1]
    if kind == "ref":
      return [
          self._evaluate_cell(key)
          for key in self._range_keys(ast[1], sheet)
      ]
    if kind == "name":
      record = self._name_record(ast[1], sheet)
      identity = record["identity"]
      if identity in names_active:
        raise _FormulaError("cyclic named range")
      return self._evaluate(
          self._parse_name(record),
          record["scope"] or sheet,
          names_active | {identity},
      )
    if kind == "unary":
      value = self._numeric(self._evaluate(ast[2], sheet, names_active))
      return value if ast[1] == "+" else -value
    if kind == "percent":
      return self._numeric(self._evaluate(ast[1], sheet, names_active)) / 100.0

    if kind == "binary":
      operator = ast[1]
      left = self._evaluate(ast[2], sheet, names_active)
      right = self._evaluate(ast[3], sheet, names_active)
      if operator == "&":
        ls = self._scalar(left)
        rs = self._scalar(right)
        return ("" if ls is None else str(ls)) + ("" if rs is None else str(rs))

      if operator in {"=", "<>", "<", ">", "<=", ">="}:
        ls = self._scalar(left)
        rs = self._scalar(right)
        if isinstance(ls, str) or isinstance(rs, str):
          l_str = ("" if ls is None else str(ls)).casefold()
          r_str = ("" if rs is None else str(rs)).casefold()
          if operator == "=":
            return l_str == r_str
          if operator == "<>":
            return l_str != r_str
          if operator == "<":
            return l_str < r_str
          if operator == ">":
            return l_str > r_str
          if operator == "<=":
            return l_str <= r_str
          return l_str >= r_str

      a, b = self._numeric(left), self._numeric(right)

      if operator == "+":
        return a + b
      if operator == "-":
        return a - b
      if operator == "*":
        return a * b
      if operator == "/":
        if b == 0:
          raise _FormulaError("#DIV/0!")
        return a / b
      if operator == "^":
        if a == 0 and b == 0:
          raise _FormulaError("#NUM!")
        try:
          return math.pow(a, b)
        except (ValueError, OverflowError) as exc:
          raise _FormulaError("#NUM!") from exc
      if operator == "=":
        return a == b
      if operator == "<>":
        return a != b
      if operator == "<":
        return a < b
      if operator == ">":
        return a > b
      if operator == "<=":
        return a <= b
      if operator == ">=":
        return a >= b

    if kind != "call":
      raise _FormulaUnsupported("unsupported AST")

    function, arguments = ast[1], ast[2]
    if function not in self.SUPPORTED_FUNCTIONS:
      reason = (
          "volatile function"
          if function in self.VOLATILE_FUNCTIONS
          else "unsupported function"
      )
      raise _FormulaUnsupported(f"{reason}: {function}")

    if function == "IF":
      if len(arguments) not in (2, 3):
        raise _FormulaError("IF argument count")
      cond_val = self._scalar(self._evaluate(arguments[0], sheet, names_active))
      condition = bool(cond_val) if isinstance(cond_val, bool) else (self._numeric(cond_val) != 0)
      if condition:
        return self._evaluate(arguments[1], sheet, names_active)
      if len(arguments) == 3:
        return self._evaluate(arguments[2], sheet, names_active)
      return False

    if function == "IFERROR":
      if len(arguments) != 2:
        raise _FormulaError("IFERROR argument count")
      try:
        return self._evaluate(arguments[0], sheet, names_active)
      except _FormulaError:
        return self._evaluate(arguments[1], sheet, names_active)

    if function == "PI":
      if arguments:
        raise _FormulaError("PI argument count")
      return math.pi

    evaluated = [
        self._evaluate(argument, sheet, names_active)
        for argument in arguments
    ]

    if function in {"ABS", "SQRT", "LN", "LOG10", "EXP", "SIN", "COS", "TAN", "DEGREES", "RADIANS"}:
      if len(evaluated) != 1:
        raise _FormulaError(f"{function} argument count")
      value = self._numeric(evaluated[0])
      if function == "ABS":
        return abs(value)
      if function == "SQRT":
        if value < 0:
          raise _FormulaError("#NUM!")
        return math.sqrt(value)
      if function == "LN":
        if value <= 0:
          raise _FormulaError("#NUM!")
        return math.log(value)
      if function == "LOG10":
        if value <= 0:
          raise _FormulaError("#NUM!")
        return math.log10(value)
      if function == "EXP":
        return math.exp(value)
      if function == "SIN":
        return math.sin(value)
      if function == "COS":
        return math.cos(value)
      if function == "TAN":
        return math.tan(value)
      if function == "DEGREES":
        return math.degrees(value)
      if function == "RADIANS":
        return math.radians(value)

    if function == "LOG":
      if len(evaluated) not in (1, 2):
        raise _FormulaError("LOG argument count")
      val = self._numeric(evaluated[0])
      base = self._numeric(evaluated[1]) if len(evaluated) == 2 else 10.0
      if val <= 0 or base <= 0 or base == 1.0:
        raise _FormulaError("#NUM!")
      return math.log(val, base)

    if function == "ROUND":
      if len(evaluated) != 2:
        raise _FormulaError("ROUND argument count")
      val = self._numeric(evaluated[0])
      digits = int(self._numeric(evaluated[1]))
      return _excel_round(val, digits)

    if function in {"ROUNDUP", "ROUNDDOWN"}:
      if len(evaluated) != 2:
        raise _FormulaError(f"{function} argument count")
      val = self._numeric(evaluated[0])
      digits = int(self._numeric(evaluated[1]))
      factor = 10.0 ** digits
      scaled = val * factor
      if function == "ROUNDUP":
        out = math.ceil(scaled) if scaled >= 0 else math.floor(scaled)
      else:
        out = math.floor(scaled) if scaled >= 0 else math.ceil(scaled)
      return out / factor

    if function == "INT":
      if len(evaluated) != 1:
        raise _FormulaError("INT argument count")
      return float(math.floor(self._numeric(evaluated[0])))

    if function == "MOD":
      if len(evaluated) != 2:
        raise _FormulaError("MOD argument count")
      n_val = self._numeric(evaluated[0])
      d_val = self._numeric(evaluated[1])
      if d_val == 0:
        raise _FormulaError("#DIV/0!")
      return n_val - d_val * math.floor(n_val / d_val)

    if function == "POWER":
      if len(evaluated) != 2:
        raise _FormulaError("POWER argument count")
      return math.pow(self._numeric(evaluated[0]), self._numeric(evaluated[1]))

    if function in {"AND", "OR"}:
      bools = []
      for item in evaluated:
        seq = item if isinstance(item, list) else [item]
        for v in seq:
          if isinstance(v, bool):
            bools.append(v)
          elif isinstance(v, (int, float)):
            bools.append(v != 0)
      if not bools:
        raise _FormulaError("#VALUE!")
      return all(bools) if function == "AND" else any(bools)

    if function == "NOT":
      if len(evaluated) != 1:
        raise _FormulaError("NOT argument count")
      v = self._scalar(evaluated[0])
      return not (bool(v) if isinstance(v, bool) else (self._numeric(v) != 0))

    if function == "SUMPRODUCT":
      if not evaluated:
        raise _FormulaError("SUMPRODUCT argument count")
      vecs = []
      for item in evaluated:
        seq = item if isinstance(item, list) else [item]
        vecs.append([float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0 for v in seq])
      length = len(vecs[0])
      if any(len(v) != length for v in vecs):
        raise _FormulaError("#VALUE!")
      return math.fsum(math.prod(v[i] for v in vecs) for i in range(length))

    if function == "ATAN2":
      if len(evaluated) != 2:
        raise _FormulaError("ATAN2 argument count")
      x_coord = self._numeric(evaluated[0])
      y_coord = self._numeric(evaluated[1])
      if x_coord == 0.0 and y_coord == 0.0:
        raise _FormulaError("#DIV/0!")
      return math.atan2(y_coord, x_coord)

    if function == "INDEX":
      if len(evaluated) not in (2, 3):
        raise _FormulaError("INDEX argument count")
      row_idx = int(self._numeric(evaluated[1]))
      col_idx = int(self._numeric(evaluated[2])) if len(evaluated) == 3 else 1
      if row_idx < 1 or col_idx < 1:
        raise _FormulaError("#VALUE!")
      arg0 = arguments[0]
      if arg0[0] == "ref":
        ref_sheet, first, last = arg0[1]
        ref_sheet = sheet if ref_sheet is None else self._sheet(ref_sheet)
        c1, r1, _, _ = _cell_parts(first)
        c2, r2, _, _ = _cell_parts(last)
        lo_c, hi_c = sorted((c1, c2))
        lo_r, hi_r = sorted((r1, r2))
        width = hi_c - lo_c + 1
        height = hi_r - lo_r + 1
        if height == 1 and width > 1 and len(evaluated) == 2:
          target_r, target_c = lo_r, lo_c + row_idx - 1
        else:
          target_r, target_c = lo_r + row_idx - 1, lo_c + col_idx - 1
        if target_r > hi_r or target_c > hi_c:
          raise _FormulaError("#REF!")
        return self._evaluate_cell((ref_sheet, f"{_column_name(target_c)}{target_r}"))
      arr = evaluated[0] if isinstance(evaluated[0], list) else [evaluated[0]]
      flat_idx = row_idx - 1
      if not 0 <= flat_idx < len(arr):
        raise _FormulaError("#REF!")
      return arr[flat_idx]

    if function == "MATCH":
      if len(evaluated) not in (2, 3):
        raise _FormulaError("MATCH argument count")
      needle = self._scalar(evaluated[0])
      haystack = evaluated[1] if isinstance(evaluated[1], list) else [evaluated[1]]
      match_type = int(self._numeric(evaluated[2])) if len(evaluated) == 3 else 1
      if match_type == 0:
        for idx, item in enumerate(haystack):
          if self._criteria_match(item, needle):
            return float(idx + 1)
        raise _FormulaError("#N/A")
      eligible = []
      for idx, item in enumerate(haystack):
        if item is None:
          continue
        try:
          cmp_ok = (float(item) <= float(needle)) if match_type == 1 else (float(item) >= float(needle))
        except (TypeError, ValueError):
          cmp_ok = (str(item).casefold() <= str(needle).casefold()) if match_type == 1 else (str(item).casefold() >= str(needle).casefold())
        if cmp_ok:
          eligible.append(idx + 1)
      if not eligible:
        raise _FormulaError("#N/A")
      return float(eligible[-1] if match_type == 1 else eligible[0])

    if function == "VLOOKUP":
      if len(evaluated) not in (3, 4):
        raise _FormulaError("VLOOKUP argument count")
      needle = self._scalar(evaluated[0])
      col_idx = int(self._numeric(evaluated[2]))
      approx = bool(self._scalar(evaluated[3])) if len(evaluated) == 4 else True
      arg1 = arguments[1]
      if arg1[0] != "ref":
        raise _FormulaError("#VALUE!")
      ref_sheet, first, last = arg1[1]
      ref_sheet = sheet if ref_sheet is None else self._sheet(ref_sheet)
      c1, r1, _, _ = _cell_parts(first)
      c2, r2, _, _ = _cell_parts(last)
      lo_c, hi_c = sorted((c1, c2))
      lo_r, hi_r = sorted((r1, r2))
      width = hi_c - lo_c + 1
      if col_idx < 1 or col_idx > width:
        raise _FormulaError("#REF!")
      chosen_r = None
      for r in range(lo_r, hi_r + 1):
        cell_val = self._evaluate_cell((ref_sheet, f"{_column_name(lo_c)}{r}"))
        if not approx:
          if self._criteria_match(cell_val, needle):
            chosen_r = r
            break
        else:
          if cell_val is not None and (self._criteria_match(cell_val, needle) or (isinstance(cell_val, (int, float)) and isinstance(needle, (int, float)) and float(cell_val) <= float(needle))):
            chosen_r = r
      if chosen_r is None:
        raise _FormulaError("#N/A")
      return self._evaluate_cell((ref_sheet, f"{_column_name(lo_c + col_idx - 1)}{chosen_r}"))

    if function == "XLOOKUP":
      if len(evaluated) not in (3, 4):
        raise _FormulaError("XLOOKUP argument count")
      needle = self._scalar(evaluated[0])
      lookup_arr = evaluated[1] if isinstance(evaluated[1], list) else [evaluated[1]]
      return_arr = evaluated[2] if isinstance(evaluated[2], list) else [evaluated[2]]
      for idx, item in enumerate(lookup_arr):
        if idx < len(return_arr) and self._criteria_match(item, needle):
          return return_arr[idx]
      if len(evaluated) == 4:
        return self._scalar(evaluated[3])
      raise _FormulaError("#N/A")

    if function in {"SUMIF", "COUNTIF"}:
      if len(evaluated) not in (2, 3):
        raise _FormulaError(f"{function} argument count")
      crit_range = evaluated[0] if isinstance(evaluated[0], list) else [evaluated[0]]
      crit = self._scalar(evaluated[1])
      if function == "COUNTIF":
        return float(sum(1 for item in crit_range if self._criteria_match(item, crit)))
      sum_range = (evaluated[2] if isinstance(evaluated[2], list) else [evaluated[2]]) if len(evaluated) == 3 else crit_range
      return math.fsum(
          float(sum_range[idx])
          for idx, item in enumerate(crit_range)
          if idx < len(sum_range)
          and self._criteria_match(item, crit)
          and isinstance(sum_range[idx], (int, float))
          and not isinstance(sum_range[idx], bool)
      )

    if function in {"SUMIFS", "COUNTIFS"}:
      if function == "SUMIFS":
        if len(evaluated) < 3 or len(evaluated) % 2 == 0:
          raise _FormulaError("SUMIFS argument count")
        sum_range = evaluated[0] if isinstance(evaluated[0], list) else [evaluated[0]]
        pairs = evaluated[1:]
      else:
        if len(evaluated) < 2 or len(evaluated) % 2 != 0:
          raise _FormulaError("COUNTIFS argument count")
        sum_range = None
        pairs = evaluated
      ranges = [pairs[i] if isinstance(pairs[i], list) else [pairs[i]] for i in range(0, len(pairs), 2)]
      crits = [self._scalar(pairs[i + 1]) for i in range(0, len(pairs), 2)]
      length = min(len(r) for r in ranges)
      if sum_range is not None:
        length = min(length, len(sum_range))
      matched = [
          idx for idx in range(length)
          if all(self._criteria_match(ranges[p][idx], crits[p]) for p in range(len(ranges)))
      ]
      if function == "COUNTIFS":
        return float(len(matched))
      return math.fsum(
          float(sum_range[idx])
          for idx in matched
          if isinstance(sum_range[idx], (int, float)) and not isinstance(sum_range[idx], bool)
      )

    if function == "NPV":
      if len(evaluated) < 2:
        raise _FormulaError("NPV argument count")
      rate = self._numeric(evaluated[0])
      if rate <= -1.0:
        raise _FormulaError("#DIV/0!")
      cashflows = []
      for val in evaluated[1:]:
        if isinstance(val, list):
          cashflows.extend(float(x) for x in val if isinstance(x, (int, float)) and not isinstance(x, bool))
        elif val is not None:
          cashflows.append(self._numeric(val))
      return math.fsum(cf / math.pow(1.0 + rate, idx + 1) for idx, cf in enumerate(cashflows))

    if function == "IRR":
      if len(evaluated) not in (1, 2):
        raise _FormulaError("IRR argument count")
      raw_cf = evaluated[0] if isinstance(evaluated[0], list) else [evaluated[0]]
      cashflows = [float(x) for x in raw_cf if isinstance(x, (int, float)) and not isinstance(x, bool)]
      guess = self._numeric(evaluated[1]) if len(evaluated) == 2 else 0.1
      return self._compute_irr(cashflows, guess)

    numbers = []
    for value in evaluated:
      if isinstance(value, list):
        numbers.extend(
            float(item)
            for item in value
            if isinstance(item, (int, float)) and not isinstance(item, bool)
        )
      elif isinstance(value, str):
        raise _FormulaUnsupported("aggregate literal text coercion unsupported")
      elif value is None:
        continue
      else:
        numbers.append(self._numeric(value))

    if function == "SUM":
      return math.fsum(numbers)
    if function == "COUNT":
      return float(len(numbers))
    if function == "AVERAGE":
      if not numbers:
        raise _FormulaError("#DIV/0!")
      return math.fsum(numbers) / len(numbers)
    if function == "MIN":
      return min(numbers, default=0.0)
    if function == "MAX":
      return max(numbers, default=0.0)
    raise _FormulaUnsupported(function)

  def _criteria_match(self, value, criterion):
    if isinstance(criterion, bool):
      return bool(value) is criterion
    if criterion is None:
      return value is None or value == ""
    text = str(criterion)
    m = re.fullmatch(r"(<=|>=|<>|=|<|>)(.*)", text)
    if m:
      op, rhs = m.groups()
      try:
        lv = float(value) if value is not None else 0.0
        rv = float(rhs.strip())
      except (TypeError, ValueError):
        lv = ("" if value is None else str(value)).casefold()
        rv = rhs.strip().casefold()
      if op == "=":
        return lv == rv
      if op == "<>":
        return lv != rv
      if op == "<":
        return lv < rv
      if op == ">":
        return lv > rv
      if op == "<=":
        return lv <= rv
      return lv >= rv
    if "*" in text or "?" in text:
      import fnmatch
      return fnmatch.fnmatchcase("" if value is None else str(value), text)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
      try:
        return math.isclose(float(value), float(text), rel_tol=self.rel_tol, abs_tol=self.abs_tol)
      except ValueError:
        return False
    return ("" if value is None else str(value)).casefold() == text.casefold()

  @staticmethod
  def _compute_irr(values, guess=0.1):
    if not values or not (any(v > 0 for v in values) and any(v < 0 for v in values)):
      raise _FormulaError("#NUM!")
    def npv_fn(r):
      return math.fsum(v / math.pow(1.0 + r, idx) for idx, v in enumerate(values))
    rate = float(guess)
    for _ in range(100):
      denom = 1.0 + rate
      if denom <= 1e-9:
        break
      val = npv_fn(rate)
      if abs(val) <= 1e-10:
        return rate
      deriv = math.fsum(-idx * v / math.pow(denom, idx + 1) for idx, v in enumerate(values) if idx > 0)
      if abs(deriv) <= 1e-14:
        break
      nxt = rate - val / deriv
      if not math.isfinite(nxt) or nxt <= -0.999999:
        break
      rate = nxt
    lo, hi = -0.9999, 1.0
    flo, fhi = npv_fn(lo), npv_fn(hi)
    for _ in range(60):
      if flo * fhi <= 0.0:
        break
      hi = hi * 2.0 + 1.0
      fhi = npv_fn(hi)
    if flo * fhi > 0.0:
      raise _FormulaError("#NUM!")
    for _ in range(120):
      mid = 0.5 * (lo + hi)
      fmid = npv_fn(mid)
      if abs(fmid) <= 1e-10:
        return mid
      if flo * fmid <= 0.0:
        hi, fhi = mid, fmid
      else:
        lo, flo = mid, fmid
    return 0.5 * (lo + hi)

  @staticmethod
  def _display_key(key):
    sheet, address = key
    return "'" + sheet.replace("'", "''") + "'!" + address

  @staticmethod
  def _cycles(graph):
    color = {}
    cycles = []
    for root in sorted(graph):
      if color.get(root, 0):
        continue
      color[root] = 1
      path = [root]
      positions = {root: 0}
      stack = [(root, iter(sorted(graph.get(root, ()))))]

      while stack:
        node, children = stack[-1]
        try:
          child = next(children)
        except StopIteration:
          stack.pop()
          color[node] = 2
          positions.pop(node, None)
          path.pop()
          continue

        if child not in graph:
          continue
        state = color.get(child, 0)
        if state == 0:
          color[child] = 1
          positions[child] = len(path)
          path.append(child)
          stack.append((child, iter(sorted(graph[child]))))
        elif state == 1:
          cycles.append(path[positions[child] :] + [child])
    return cycles

  def audit(self, path):
    self._reset()
    workbook_path = "xl/workbook.xml"
    relationship_path = "xl/_rels/workbook.xml.rels"

    with zipfile.ZipFile(path, "r") as archive:
      infos = archive.infolist()
      if len({info.filename for info in infos}) != len(infos):
        raise ValueError("duplicate ZIP member names")
      if sum(info.file_size for info in infos) > self.max_total_bytes:
        raise ValueError("uncompressed package size exceeds limit")

      package_names = set(archive.namelist())
      workbook = self._xml(archive, workbook_path)
      relationships = self._xml(archive, relationship_path)
      rels = {}

      for relationship in relationships:
        identity = relationship.get("Id")
        if identity in rels:
          raise ValueError("duplicate relationship id")
        rels[identity] = {
            "target": relationship.get("Target", ""),
            "type": relationship.get("Type", ""),
            "external": relationship.get("TargetMode") == "External",
        }

      shared_strings = []
      string_path = None
      for relationship in rels.values():
        if (
            relationship["type"].endswith("/sharedStrings")
            and not relationship["external"]
        ):
          string_path = self._target(workbook_path, relationship["target"])
          break
      if string_path is None and "xl/sharedStrings.xml" in package_names:
        string_path = "xl/sharedStrings.xml"
      if string_path is not None:
        strings = self._xml(archive, string_path)
        shared_strings = [
            self._rich_text(item)
            for item in strings.findall("s:si", self.NS)
        ]

      sheet_nodes = workbook.findall("s:sheets/s:sheet", self.NS)
      for index, node in enumerate(sheet_nodes):
        name = node.get("name")
        if not name or name.casefold() in self.sheet_lookup:
          raise ValueError("missing or duplicate sheet name")
        self.sheet_lookup[name.casefold()] = name
        relationship_id = node.get("{" + self.NS["r"] + "}id")
        relationship = rels.get(relationship_id)
        if relationship is None or relationship["external"]:
          raise ValueError(f"invalid worksheet relationship: {name}")

        sheet_path = self._target(workbook_path, relationship["target"])
        self.sheets.append({
            "index": index,
            "name": name,
            "state": node.get("state", "visible"),
            "path": sheet_path,
            "relationship_type": relationship["type"],
            "hidden_rows": [],
            "hidden_columns": [],
        })

      for node in workbook.findall("s:definedNames/s:definedName", self.NS):
        name = node.get("name", "")
        scope_index = node.get("localSheetId")
        scope = None
        scope_error = None
        if scope_index is not None:
          try:
            index = int(scope_index)
            if not 0 <= index < len(self.sheets):
              raise ValueError
            scope = self.sheets[index]["name"]
          except ValueError:
            scope_error = "invalid localSheetId"

        identity = (
            scope.casefold() if scope is not None else None,
            name.casefold(),
        )
        record = {
            "name": name,
            "scope": scope,
            "formula": node.text or "",
            "hidden": node.get("hidden", "0") in {"1", "true"},
            "identity": identity,
            "scope_error": scope_error,
        }
        self.name_records.append(record)
        if identity in self.names:
          record["scope_error"] = "duplicate defined name"
        else:
          self.names[identity] = record

      for sheet in self.sheets:
        if not sheet["relationship_type"].endswith("/worksheet"):
          self.issues.append({
              "sheet": sheet["name"],
              "issue": "non_worksheet_sheet_not_parsed",
          })
          continue

        root = self._xml(archive, sheet["path"])
        shared_masters = {}
        shared_followers = []

        for column in root.findall("s:cols/s:col", self.NS):
          if column.get("hidden", "0") in {"1", "true"}:
            sheet["hidden_columns"].append({
                "min": int(column.get("min")),
                "max": int(column.get("max")),
            })

        for row in root.findall("s:sheetData/s:row", self.NS):
          if row.get("hidden", "0") in {"1", "true"}:
            sheet["hidden_rows"].append(int(row.get("r")))

          for cell in row.findall("s:c", self.NS):
            address = _canonical_cell(cell.get("r", ""))
            key = (sheet["name"], address)
            if key in self.cells:
              raise ValueError("duplicate cell address")

            cached, present, value_type = self._cached(cell, shared_strings)
            formula_node = cell.find("s:f", self.NS)
            formula = (
                None if formula_node is None else formula_node.text or ""
            )
            attributes = (
                {} if formula_node is None else dict(formula_node.attrib)
            )
            record = {
                "sheet": sheet["name"],
                "address": address,
                "formula": formula,
                "formula_attributes": attributes,
                "cached_value": cached,
                "cache_present": present,
                "value_type": value_type,
            }
            self.cells[key] = record

            if formula_node is not None:
              formula_type = attributes.get("t", "normal")
              if formula_type == "shared":
                shared_id = attributes.get("si")
                if shared_id is None:
                  self.ast_errors[key] = "missing shared id"
                elif formula:
                  if shared_id in shared_masters:
                    raise ValueError("duplicate shared formula master")
                  shared_masters[shared_id] = (address, formula)
                else:
                  shared_followers.append((key, shared_id))
              elif formula_type != "normal":
                self.ast_errors[key] = (
                    f"unsupported formula type: {formula_type}"
                )

        for key, shared_id in shared_followers:
          master = shared_masters.get(shared_id)
          if master is None:
            self.ast_errors[key] = "missing shared formula master"
            continue
          try:
            self.cells[key]["formula"] = self._translate_shared(
                master[1], master[0], key[1]
            )
          except (
              _FormulaUnsupported,
              _FormulaError,
              RecursionError,
          ) as exc:
            self.ast_errors[key] = str(exc)

      calculation = workbook.find("s:calcPr", self.NS)
      calc_properties = (
          {} if calculation is None else dict(calculation.attrib)
      )
      external_links = sorted(
          name
          for name in package_names
          if name.startswith("xl/externalLinks/")
          and name.endswith(".xml")
          and "/_rels/" not in name
      )

    for key, record in self.cells.items():
      if record["formula"] is None or key in self.ast_errors:
        continue
      try:
        self.asts[key] = _FormulaParser(record["formula"]).parse()
      except (_FormulaUnsupported, _FormulaError, RecursionError) as exc:
        self.ast_errors[key] = str(exc)

    named_witnesses = []
    default_sheet = self.sheets[0]["name"] if self.sheets else ""
    for record in self.name_records:
      witness = {
          "name": record["name"],
          "scope": record["scope"],
          "formula": record["formula"],
          "hidden": record["hidden"],
          "dependencies": [],
      }
      if record["scope_error"]:
        witness.update({
            "status": "broken",
            "reason": record["scope_error"],
        })
      elif "#REF!" in record["formula"].upper():
        witness.update({
            "status": "broken",
            "reason": "explicit_ref_error",
        })
      else:
        try:
          dependencies = self._dependencies(
              self._parse_name(record),
              record["scope"] or default_sheet,
              {record["identity"]},
          )
          witness.update({
              "status": "resolved",
              "dependencies": sorted(
                  self._display_key(key) for key in dependencies
              ),
          })
        except _FormulaError as exc:
          witness.update({"status": "broken", "reason": str(exc)})
        except (_FormulaUnsupported, RecursionError) as exc:
          witness.update({
              "status": "unverified",
              "reason": str(exc),
          })
      named_witnesses.append(witness)

    graph = {}
    formula_witnesses = []
    for key in sorted(self.cells):
      record = self.cells[key]
      if record["formula"] is None:
        continue

      witness = {
          "cell": self._display_key(key),
          "formula": record["formula"],
          "formula_attributes": record["formula_attributes"],
          "cached_value": record["cached_value"],
          "cache_present": record["cache_present"],
          "dependencies": [],
          "dependency_status": "complete",
          "recomputed_value": None,
      }

      if key in self.ast_errors:
        witness.update({
            "dependency_status": "unverified",
            "dependency_reason": self.ast_errors[key],
        })
        graph[key] = set()
      else:
        try:
          dependencies = self._dependencies(self.asts[key], key[0])
          graph[key] = dependencies
          witness["dependencies"] = sorted(
              self._display_key(value) for value in dependencies
          )
        except (_FormulaUnsupported, _FormulaError, RecursionError) as exc:
          graph[key] = set()
          witness.update({
              "dependency_status": "unverified",
              "dependency_reason": str(exc),
          })

      try:
        computed = self._evaluate_cell(key)
        witness["recomputed_value"] = computed
        if not record["cache_present"]:
          witness["cache_status"] = "missing"
        else:
          cached = record["cached_value"]
          if (
              isinstance(computed, (int, float))
              and not isinstance(computed, bool)
              and isinstance(cached, (int, float))
              and not isinstance(cached, bool)
          ):
            equal = math.isclose(
                computed,
                cached,
                rel_tol=self.rel_tol,
                abs_tol=self.abs_tol,
            )
            witness["absolute_drift"] = abs(computed - cached)
          else:
            equal = type(computed) is type(cached) and computed == cached
          witness["cache_status"] = "consistent" if equal else "stale"
      except _FormulaError as exc:
        witness.update({
            "cache_status": "unverified",
            "evaluation_status": "formula_error",
            "reason": str(exc),
        })
      except (
          _FormulaUnsupported,
          RecursionError,
          OverflowError,
          ZeroDivisionError,
          ValueError,
      ) as exc:
        witness.update({
            "cache_status": "unverified",
            "evaluation_status": "unsupported_or_numeric_limit",
            "reason": str(exc),
        })

      formula_witnesses.append(witness)

    cycle_witnesses = [
        [self._display_key(key) for key in cycle]
        for cycle in self._cycles(graph)
    ]

    counts = {
        status: sum(
            witness["cache_status"] == status for witness in formula_witnesses
        )
        for status in ("consistent", "stale", "missing", "unverified")
    }
    broken_names = sum(
        witness["status"] == "broken" for witness in named_witnesses
    )
    incomplete_dependencies = sum(
        witness["dependency_status"] != "complete"
        for witness in formula_witnesses
    )

    recalculation_requested = any(
        calc_properties.get(key, "").lower() in {"1", "true"}
        for key in ("fullCalcOnLoad", "forceFullCalc")
    )
    if calc_properties.get("calcMode") == "manual":
      self.issues.append({"issue": "manual_calculation_mode"})
    if recalculation_requested:
      self.issues.append({"issue": "workbook_requests_recalculation"})
    if external_links:
      self.issues.append({"issue": "external_links_present"})

    has_defect = (
        counts["stale"] > 0
        or counts["missing"] > 0
        or broken_names > 0
        or bool(cycle_witnesses)
    )
    incomplete = (
        counts["unverified"] > 0
        or incomplete_dependencies > 0
        or any(w["status"] == "unverified" for w in named_witnesses)
        or bool(external_links)
        or any(
            issue["issue"] == "non_worksheet_sheet_not_parsed"
            for issue in self.issues
        )
    )

    return {
        "certificate_type": "SpreadsheetLineageAndDriftCertificate",
        "schema_version": 1,
        "status": (
            "issues_detected"
            if has_defect
            else "partial_audit"
            if incomplete
            else "consistent_with_supported_evaluator"
        ),
        "freshness_proven_for_arbitrary_excel_formulas": False,
        "cache_comparison_basis": (
            "recursive_recalculation_from_stored_nonformula_inputs"
        ),
        "absolute_tolerance": self.abs_tol,
        "relative_tolerance": self.rel_tol,
        "sheet_count": len(self.sheets),
        "cell_count": len(self.cells),
        "formula_count": len(formula_witnesses),
        "cache_counts": counts,
        "broken_named_range_count": broken_names,
        "incomplete_dependency_count": incomplete_dependencies,
        "calculation_properties": calc_properties,
        "external_link_parts": external_links,
        "sheets": self.sheets,
        "hidden_sheets": [
            sheet["name"]
            for sheet in self.sheets
            if sheet["state"] != "visible"
        ],
        "named_ranges": named_witnesses,
        "formula_cells": formula_witnesses,
        "dependency_edges": sorted([
            [self._display_key(source), self._display_key(target)]
            for source, targets in graph.items()
            for target in targets
        ]),
        "cycle_witnesses": cycle_witnesses,
        "issues": self.issues,
    }


# ---------------------------------------------------------------------------
# 5. Standalone Formula Evaluator & Raw IFC / DXF Geometry Bridge (Aurexis Harness)
# ---------------------------------------------------------------------------

import fnmatch
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RiskEvaluation:
  feasible: bool
  score: float
  slacks: tuple[float, ...]
  cost: float


class ExcelError(Exception):
  def __init__(self, code: str) -> None:
    super().__init__(code)
    self.code = code


@dataclass(frozen=True)
class ExcelReference:
  sheet: str
  addresses: tuple[str, ...]


class SpreadsheetFormulaEvaluator:
  """Standalone dictionary-backed Excel formula evaluator for in-memory sheets."""

  _token_pattern = re.compile(
      r"""
      \s*(?:
          (?P<string>"(?:[^"]|"")*")
        | (?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
        | (?P<reference>(?:(?:'[^']+'|[A-Za-z_][A-Za-z0-9_. ]*)!)?\$?[A-Z]{1,3}\$?\d+\b(?!\s*\())
        | (?P<identifier>[A-Za-z_][A-Za-z0-9_.]*)
        | (?P<operator><>|<=|>=|[+\-*/^%&=<>():,;])
      )
      """,
      re.VERBOSE,
  )

  def __init__(
      self,
      cells,
      formulas=None,
      default_sheet="Sheet1",
  ):
    self.cells = {str(k): v for k, v in cells.items()}
    self.formulas = {} if formulas is None else dict(formulas)
    self.default_sheet = default_sheet
    self._stack = []

  def _key(self, sheet, address):
    clean_sheet = sheet.strip("'")
    clean_address = address.replace("$", "").upper()
    return f"{clean_sheet}!{clean_address}"

  def _split_reference(self, token):
    if "!" in token:
      sheet, address = token.rsplit("!", 1)
      return sheet.strip("'").replace("''", "'"), address
    return self.default_sheet, token

  def _address_parts(self, address):
    col, row, _, _ = _cell_parts(address)
    return col, row

  def _resolve_cell(self, sheet, address):
    key = self._key(sheet, address)
    clean_addr = address.replace("$", "").upper()
    for cand in (key, f"'{sheet}'!{clean_addr}", clean_addr, address):
      if cand in self.formulas:
        return self._evaluate_formula_cell(cand)
      if cand in self.cells:
        val = self.cells[cand]
        if isinstance(val, str) and val.startswith("="):
          return self.evaluate(val, cand)
        return val
    return None

  def _evaluate_formula_cell(self, key):
    if key in self._stack:
      raise ExcelError("#CIRC!")
    self._stack.append(key)
    try:
      return self.evaluate(self.formulas[key], key)
    finally:
      self._stack.pop()

  def evaluate(self, formula, origin="Sheet1!A1"):
    text = formula[1:] if str(formula).startswith("=") else str(formula)
    tokens = self._tokenize(text)
    parser = _StandaloneFormulaParser(self, tokens, origin)
    value = parser.parse_expression()
    if parser.position != len(tokens):
      raise ExcelError("#VALUE!")
    return self._scalar(value)

  def _tokenize(self, text):
    tokens = []
    pos = 0
    while pos < len(text):
      m = self._token_pattern.match(text, pos)
      if m is None or m.lastgroup is None:
        raise ExcelError("#VALUE!")
      pos = m.end()
      tokens.append((m.lastgroup, m.group(m.lastgroup)))
    return tokens

  def reference(self, token):
    sheet, address = self._split_reference(token)
    if ":" not in address:
      return ExcelReference(sheet, (address.replace("$", "").upper(),))
    left, right = address.split(":", 1)
    c1, r1 = self._address_parts(left)
    c2, r2 = self._address_parts(right)
    addrs = [
        f"{_column_name(c)}{r}"
        for r in range(min(r1, r2), max(r1, r2) + 1)
        for c in range(min(c1, c2), max(c1, c2) + 1)
    ]
    return ExcelReference(sheet, tuple(addrs))

  def reference_values(self, ref):
    return [self._resolve_cell(ref.sheet, addr) for addr in ref.addresses]

  def _scalar(self, value):
    if isinstance(value, ExcelReference):
      vals = self.reference_values(value)
      if not vals or vals[0] is None:
        return 0.0
      return vals[0]
    return value

  def _flatten(self, value):
    if isinstance(value, ExcelReference):
      return self.reference_values(value)
    if isinstance(value, (list, tuple)):
      out = []
      for item in value:
        out.extend(self._flatten(item))
      return out
    return [value]

  def _number(self, value):
    scalar = self._scalar(value)
    if isinstance(scalar, bool):
      return 1.0 if scalar else 0.0
    if scalar is None or scalar == "":
      return 0.0
    if isinstance(scalar, (int, float)):
      return float(scalar)
    try:
      return float(str(scalar).strip())
    except ValueError as exc:
      raise ExcelError("#VALUE!") from exc

  def _criteria_match(self, value, criteria):
    crit = self._scalar(criteria)
    if isinstance(crit, bool):
      return bool(value) is crit
    text = str(crit)
    m = re.fullmatch(r"(<=|>=|<>|=|<|>)(.*)", text)
    if m:
      op, rhs = m.groups()
      try:
        lv = self._number(value)
        rv = self._number(rhs)
      except ExcelError:
        lv = str(value).casefold()
        rv = rhs.strip().casefold()
      if op == "=":
        return lv == rv
      if op == "<>":
        return lv != rv
      if op == "<":
        return lv < rv
      if op == ">":
        return lv > rv
      if op == "<=":
        return lv <= rv
      return lv >= rv
    if "*" in text or "?" in text:
      return fnmatch.fnmatchcase(str(value), text)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
      try:
        return math.isclose(float(value), float(text), rel_tol=1e-9, abs_tol=1e-9)
      except ValueError:
        return False
    return str(value).casefold() == text.casefold()

  def call(self, name, args):
    upper = name.upper()
    if upper == "IF":
      cond = bool(self._scalar(args[0]))
      return args[1] if cond and len(args) > 1 else (args[2] if len(args) > 2 else False)
    if upper == "IFERROR":
      val = args[0]
      return args[1] if isinstance(val, ExcelError) else val
    if upper == "PI":
      return math.pi
    if upper == "ABS":
      return abs(self._number(args[0]))
    if upper == "ROUND":
      return _excel_round(self._number(args[0]), int(self._number(args[1])))
    if upper in {"ROUNDUP", "ROUNDDOWN"}:
      val = self._number(args[0])
      digits = int(self._number(args[1]))
      factor = 10.0 ** digits
      scaled = val * factor
      out = (math.ceil(scaled) if scaled >= 0 else math.floor(scaled)) if upper == "ROUNDUP" else (math.floor(scaled) if scaled >= 0 else math.ceil(scaled))
      return out / factor
    if upper == "SUMPRODUCT":
      vecs = [[self._number(x) for x in self._flatten(a)] for a in args]
      n_len = len(vecs[0])
      if any(len(v) != n_len for v in vecs):
        raise ExcelError("#VALUE!")
      return math.fsum(math.prod(v[i] for v in vecs) for i in range(n_len))
    if upper == "SQRT":
      return math.sqrt(self._number(args[0]))
    if upper == "LN":
      return math.log(self._number(args[0]))
    if upper == "LOG":
      base = self._number(args[1]) if len(args) > 1 else 10.0
      return math.log(self._number(args[0]), base)
    if upper == "LOG10":
      return math.log10(self._number(args[0]))
    if upper == "EXP":
      return math.exp(self._number(args[0]))
    if upper == "SIN":
      return math.sin(self._number(args[0]))
    if upper == "COS":
      return math.cos(self._number(args[0]))
    if upper == "TAN":
      return math.tan(self._number(args[0]))
    if upper == "ATAN2":
      return math.atan2(self._number(args[1]), self._number(args[0]))
    if upper == "DEGREES":
      return math.degrees(self._number(args[0]))
    if upper == "RADIANS":
      return math.radians(self._number(args[0]))
    if upper in {"SUM", "AVERAGE", "MIN", "MAX", "COUNT"}:
      vals = []
      for arg in args:
        if isinstance(arg, ExcelReference):
          for v in self.reference_values(arg):
            if isinstance(v, ExcelError):
              raise v
            if isinstance(v, (int, float)) and not isinstance(v, bool):
              vals.append(float(v))
        else:
          for v in self._flatten(arg):
            if isinstance(v, ExcelError):
              raise v
            if v is None or v == "":
              continue
            vals.append(self._number(v))
      if upper == "SUM":
        return math.fsum(vals)
      if upper == "COUNT":
        return float(len(vals))
      if upper == "AVERAGE":
        if not vals:
          raise ExcelError("#DIV/0!")
        return math.fsum(vals) / len(vals)
      if upper == "MIN":
        return min(vals) if vals else 0.0
      return max(vals) if vals else 0.0
    if upper == "INDEX":
      row = int(self._number(args[1]))
      col = int(self._number(args[2])) if len(args) > 2 else 1
      if isinstance(args[0], ExcelReference):
        ref = args[0]
        c1, r1 = self._address_parts(ref.addresses[0])
        c2, r2 = self._address_parts(ref.addresses[-1])
        width = abs(c2 - c1) + 1
        height = abs(r2 - r1) + 1
        if height == 1 and width > 1 and len(args) == 2:
          sel_r, sel_c = min(r1, r2), min(c1, c2) + row - 1
        else:
          sel_r, sel_c = min(r1, r2) + row - 1, min(c1, c2) + col - 1
        return self._resolve_cell(ref.sheet, f"{_column_name(sel_c)}{sel_r}")
      arr = self._flatten(args[0])
      return arr[row - 1]
    if upper == "MATCH":
      needle = self._scalar(args[0])
      vals = self._flatten(args[1])
      mtype = int(self._number(args[2])) if len(args) > 2 else 1
      if mtype == 0:
        for idx, val in enumerate(vals):
          if self._criteria_match(val, needle):
            return idx + 1
        raise ExcelError("#N/A")
      elig = [(idx + 1, val) for idx, val in enumerate(vals) if (val <= needle if mtype == 1 else val >= needle)]
      if not elig:
        raise ExcelError("#N/A")
      return elig[-1][0] if mtype == 1 else elig[0][0]
    if upper == "VLOOKUP":
      needle = self._scalar(args[0])
      table = args[1]
      col_idx = int(self._number(args[2]))
      approx = bool(self._scalar(args[3])) if len(args) > 3 else True
      if not isinstance(table, ExcelReference):
        raise ExcelError("#VALUE!")
      vals = self.reference_values(table)
      c1, r1 = self._address_parts(table.addresses[0])
      c2, r2 = self._address_parts(table.addresses[-1])
      width = abs(c2 - c1) + 1
      height = abs(r2 - r1) + 1
      rows = [vals[i * width : (i + 1) * width] for i in range(height)]
      chosen = None
      for row in rows:
        if not approx:
          if self._criteria_match(row[0], needle):
            chosen = row
            break
        elif isinstance(row[0], (int, float)) and not isinstance(row[0], bool) and isinstance(needle, (int, float)) and not isinstance(needle, bool):
          if float(row[0]) <= float(needle):
            if chosen is None or float(row[0]) >= float(chosen[0]):
              chosen = row
          elif chosen is not None:
            break
        elif self._criteria_match(row[0], needle):
          chosen = row
      if chosen is None or not 1 <= col_idx <= width:
        raise ExcelError("#N/A")
      return chosen[col_idx - 1]
    if upper == "XLOOKUP":
      needle = self._scalar(args[0])
      lvals = self._flatten(args[1])
      rvals = self._flatten(args[2])
      for idx, val in enumerate(lvals):
        if self._criteria_match(val, needle):
          return rvals[idx]
      if len(args) > 3:
        return args[3]
      raise ExcelError("#N/A")
    if upper in {"SUMIF", "COUNTIF"}:
      crange = self._flatten(args[0])
      crit = args[1]
      if upper == "COUNTIF":
        return sum(1 for v in crange if self._criteria_match(v, crit))
      srange = self._flatten(args[2]) if len(args) > 2 else crange
      return math.fsum(self._number(srange[i]) for i, v in enumerate(crange) if i < len(srange) and self._criteria_match(v, crit))
    if upper in {"SUMIFS", "COUNTIFS"}:
      if upper == "SUMIFS":
        trange = self._flatten(args[0])
        pairs = args[1:]
      else:
        trange = None
        pairs = args
      ranges = [self._flatten(pairs[i]) for i in range(0, len(pairs), 2)]
      crits = pairs[1::2]
      length = min(len(r) for r in ranges)
      if trange is not None:
        length = min(length, len(trange))
      sel = [i for i in range(length) if all(self._criteria_match(ranges[p][i], crits[p]) for p in range(len(ranges)))]
      return len(sel) if upper == "COUNTIFS" else math.fsum(self._number(trange[i]) for i in sel)
    if upper == "NPV":
      rate = self._number(args[0])
      vals = self._flatten(args[1:])
      return math.fsum(self._number(v) / math.pow(1.0 + rate, i + 1) for i, v in enumerate(vals))
    if upper == "IRR":
      vals = [self._number(v) for v in self._flatten(args[0])]
      guess = self._number(args[1]) if len(args) > 1 else 0.1
      return SpreadsheetLineageAndDriftAuditor._compute_irr(vals, guess)
    raise ExcelError("#NAME?")


class _StandaloneFormulaParser:
  def __init__(self, evaluator, tokens, origin):
    self.evaluator = evaluator
    self.tokens = tokens
    self.position = 0
    self.origin = origin

  def _peek(self, val=None):
    if self.position >= len(self.tokens):
      return False
    return val is None or self.tokens[self.position][1] == val

  def _take(self):
    if self.position >= len(self.tokens):
      raise ExcelError("#VALUE!")
    tok = self.tokens[self.position]
    self.position += 1
    return tok

  def parse_expression(self):
    return self._parse_compare()

  def _parse_compare(self):
    left = self._parse_concat()
    if self.position < len(self.tokens) and self.tokens[self.position][1] in {"=", "<>", "<", ">", "<=", ">="}:
      op = self._take()[1]
      right = self._parse_concat()
      lv = self.evaluator._scalar(left)
      rv = self.evaluator._scalar(right)
      # Excel comparison rules: numbers < strings < booleans; strings are case-insensitive
      def _excel_key(v):
        if v is None:
          return (0, 0.0)
        if isinstance(v, bool):
          return (2, 1 if v else 0)
        if isinstance(v, (int, float)):
          return (0, float(v))
        return (1, str(v).casefold())
      lk, rk = _excel_key(lv), _excel_key(rv)
      if op == "=":
        return lk == rk
      if op == "<>":
        return lk != rk
      if op == "<":
        return lk < rk
      if op == ">":
        return lk > rk
      if op == "<=":
        return lk <= rk
      return lk >= rk
    return left

  def _parse_concat(self):
    val = self._parse_add()
    while self._peek("&"):
      self._take()
      right = self._parse_add()
      val = str(self.evaluator._scalar(val)) + str(self.evaluator._scalar(right))
    return val

  def _parse_add(self):
    val = self._parse_multiply()
    while self.position < len(self.tokens) and self.tokens[self.position][1] in {"+", "-"}:
      op = self._take()[1]
      right = self._parse_multiply()
      val = self.evaluator._number(val) + self.evaluator._number(right) if op == "+" else self.evaluator._number(val) - self.evaluator._number(right)
    return val

  def _parse_multiply(self):
    val = self._parse_power()
    while self.position < len(self.tokens) and self.tokens[self.position][1] in {"*", "/"}:
      op = self._take()[1]
      right = self._parse_power()
      if op == "*":
        val = self.evaluator._number(val) * self.evaluator._number(right)
      else:
        div = self.evaluator._number(right)
        if div == 0.0:
          raise ExcelError("#DIV/0!")
        val = self.evaluator._number(val) / div
    return val

  def _parse_power(self):
    val = self._parse_unary()
    while self._peek("^"):
      self._take()
      val = math.pow(self.evaluator._number(val), self.evaluator._number(self._parse_unary()))
    return val

  def _parse_unary(self):
    if self._peek("+"):
      self._take()
      return self._parse_unary()
    if self._peek("-"):
      self._take()
      return -self.evaluator._number(self._parse_unary())
    val = self._parse_primary()
    while self._peek("%"):
      self._take()
      val = self.evaluator._number(val) / 100.0
    return val

  def _parse_primary(self):
    if self._peek("("):
      self._take()
      val = self.parse_expression()
      if not self._peek(")"):
        raise ExcelError("#VALUE!")
      self._take()
      return val
    kind, tok = self._take()
    if kind == "number":
      return float(tok)
    if kind == "string":
      return tok[1:-1].replace('""', '"')
    if kind == "reference":
      ref = self.evaluator.reference(tok)
      if self._peek(":"):
        self._take()
        _, rtok = self._take()
        ls, la = self.evaluator._split_reference(tok)
        rs, ra = self.evaluator._split_reference(rtok)
        if ls != rs:
          raise ExcelError("#REF!")
        return self.evaluator.reference(f"{ls}!{la}:{ra}")
      return ref
    if kind == "identifier":
      if self._peek("("):
        self._take()
        # Short-circuit IF and IFERROR so untaken branches do not trigger #DIV/0!
        upper_tok = tok.upper()
        if upper_tok in {"IF", "IFERROR"}:
          raw_arg_slices = []
          if not self._peek(")"):
            depth = 0
            start_pos = self.position
            while self.position < len(self.tokens):
              cur_tok = self.tokens[self.position][1]
              if cur_tok == "(":
                depth += 1
              elif cur_tok == ")":
                if depth == 0:
                  raw_arg_slices.append(self.tokens[start_pos : self.position])
                  break
                depth -= 1
              elif cur_tok in {",", ";"} and depth == 0:
                raw_arg_slices.append(self.tokens[start_pos : self.position])
                start_pos = self.position + 1
              self.position += 1
          if not self._peek(")"):
            raise ExcelError("#VALUE!")
          self._take()
          def _eval_slice(sl):
            sub_p = _StandaloneFormulaParser(self.evaluator, sl, self.origin)
            return sub_p.parse_expression()
          if upper_tok == "IF":
            if len(raw_arg_slices) not in (2, 3):
              raise ExcelError("#VALUE!")
            cond = bool(self.evaluator._scalar(_eval_slice(raw_arg_slices[0])))
            if cond:
              return _eval_slice(raw_arg_slices[1])
            return _eval_slice(raw_arg_slices[2]) if len(raw_arg_slices) == 3 else False
          if len(raw_arg_slices) != 2:
            raise ExcelError("#VALUE!")
          try:
            res_first = _eval_slice(raw_arg_slices[0])
            if isinstance(res_first, ExcelError):
              return _eval_slice(raw_arg_slices[1])
            return res_first
          except ExcelError:
            return _eval_slice(raw_arg_slices[1])

        args = []
        if not self._peek(")"):
          while True:
            args.append(self.parse_expression())
            if self._peek(",") or self._peek(";"):
              self._take()
              continue
            break
        if not self._peek(")"):
          raise ExcelError("#VALUE!")
        self._take()
        try:
          return self.evaluator.call(tok, args)
        except ExcelError as exc:
          return exc
      if tok.upper() == "TRUE":
        return True
      if tok.upper() == "FALSE":
        return False
      return tok
    raise ExcelError("#VALUE!")


def _mat4_identity():
  return (
      (1.0, 0.0, 0.0, 0.0),
      (0.0, 1.0, 0.0, 0.0),
      (0.0, 0.0, 1.0, 0.0),
      (0.0, 0.0, 0.0, 1.0),
  )


def _mat4_mul(left, right):
  return tuple(
      tuple(math.fsum(left[r][k] * right[k][c] for k in range(4)) for c in range(4))
      for r in range(4)
  )


def _mat4_point(matrix, pt):
  return (
      matrix[0][0] * pt[0] + matrix[0][1] * pt[1] + matrix[0][2] * pt[2] + matrix[0][3],
      matrix[1][0] * pt[0] + matrix[1][1] * pt[1] + matrix[1][2] * pt[2] + matrix[1][3],
      matrix[2][0] * pt[0] + matrix[2][1] * pt[1] + matrix[2][2] * pt[2] + matrix[2][3],
  )


def _mat4_vec(matrix, vec):
  return (
      matrix[0][0] * vec[0] + matrix[0][1] * vec[1] + matrix[0][2] * vec[2],
      matrix[1][0] * vec[0] + matrix[1][1] * vec[1] + matrix[1][2] * vec[2],
      matrix[2][0] * vec[0] + matrix[2][1] * vec[1] + matrix[2][2] * vec[2],
  )


def _split_step_args(text):
  result = []
  start = 0
  depth = 0
  quote = False
  for idx, ch in enumerate(text):
    if ch == "'":
      quote = not quote
    elif not quote:
      if ch == "(":
        depth += 1
      elif ch == ")":
        depth -= 1
      elif ch == "," and depth == 0:
        result.append(text[start:idx].strip())
        start = idx + 1
  result.append(text[start:].strip())
  return result


def _step_scan_entities(text):
  entities = {}
  pattern = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\(", re.IGNORECASE)
  for m in pattern.finditer(text):
    eid = int(m.group(1))
    etype = m.group(2).upper()
    start = m.end()
    depth = 1
    quote = False
    idx = start
    while idx < len(text) and depth:
      ch = text[idx]
      if ch == "'" and (idx == 0 or text[idx - 1] != "\\"):
        quote = not quote
      elif not quote:
        if ch == "(":
          depth += 1
        elif ch == ")":
          depth -= 1
      idx += 1
    if depth == 0:
      entities[eid] = (etype, _split_step_args(text[start : idx - 1]))
  return entities


def _step_ref(val):
  m = re.fullmatch(r"\s*#(\d+)\s*", val or "")
  return None if m is None else int(m.group(1))


def _step_real(val, default=0.0):
  try:
    return float(str(val).strip().replace("D", "E").replace("d", "e"))
  except ValueError:
    return default


def _step_list(val):
  clean = str(val).strip()
  if not clean.startswith("(") or not clean.endswith(")"):
    return []
  return _split_step_args(clean[1:-1])


def _ifc_point(entities, eid):
  if eid is None or eid not in entities:
    return (0.0, 0.0, 0.0)
  etype, args = entities[eid]
  if etype != "IFCCARTESIANPOINT":
    return (0.0, 0.0, 0.0)
  vals = _step_list(args[0]) if args else []
  vals += ["0", "0", "0"]
  return (_step_real(vals[0]), _step_real(vals[1]), _step_real(vals[2]))


def _ifc_direction(entities, eid, fallback):
  if eid is None or eid not in entities:
    return fallback
  etype, args = entities[eid]
  if etype != "IFCDIRECTION":
    return fallback
  vals = _step_list(args[0]) if args else []
  vals += ["0", "0", "1"]
  raw = (_step_real(vals[0]), _step_real(vals[1]), _step_real(vals[2]))
  return _unit(raw) if _norm(raw) > 1e-14 else fallback


def _ifc_axis_placement(entities, eid):
  if eid is None or eid not in entities:
    return _mat4_identity(), (0.0, 0.0, 1.0)
  etype, args = entities[eid]
  if etype not in {"IFCAXIS2PLACEMENT3D", "IFCAXIS2PLACEMENT2D"}:
    return _mat4_identity(), (0.0, 0.0, 1.0)
  loc = _ifc_point(entities, _step_ref(args[0]) if args else None)
  if etype == "IFCAXIS2PLACEMENT2D":
    z_ax = (0.0, 0.0, 1.0)
    ref_ax = _ifc_direction(entities, _step_ref(args[1]) if len(args) > 1 else None, (1.0, 0.0, 0.0))
  else:
    z_ax = _ifc_direction(entities, _step_ref(args[1]) if len(args) > 1 else None, (0.0, 0.0, 1.0))
    ref_ax = _ifc_direction(entities, _step_ref(args[2]) if len(args) > 2 else None, (1.0, 0.0, 0.0))
  proj = _sub(ref_ax, _mul(z_ax, _dot(ref_ax, z_ax)))
  x_ax = _unit(proj) if _norm(proj) > 1e-12 else (1.0, 0.0, 0.0)
  y_ax = _unit(_cross(z_ax, x_ax))
  mat = (
      (x_ax[0], y_ax[0], z_ax[0], loc[0]),
      (x_ax[1], y_ax[1], z_ax[1], loc[1]),
      (x_ax[2], y_ax[2], z_ax[2], loc[2]),
      (0.0, 0.0, 0.0, 1.0),
  )
  return mat, z_ax


def _ifc_placement_matrix(entities, eid, cache, visiting=None):
  if eid is None or eid not in entities:
    return _mat4_identity()
  if eid in cache:
    return cache[eid]
  visiting = set() if visiting is None else visiting
  if eid in visiting:
    return _mat4_identity()
  etype, args = entities[eid]
  if etype != "IFCLOCALPLACEMENT":
    mat, _ = _ifc_axis_placement(entities, eid)
    cache[eid] = mat
    return mat
  # ISO 10303-21 IfcLocalPlacement(PlacementRelTo, RelativePlacement)
  parent_id = _step_ref(args[0]) if args else None
  rel_id = _step_ref(args[1]) if len(args) > 1 else None
  local_mat, _ = _ifc_axis_placement(entities, rel_id)
  parent_mat = _ifc_placement_matrix(entities, parent_id, cache, visiting | {eid})
  mat = _mat4_mul(parent_mat, local_mat)
  cache[eid] = mat
  return mat


def _ifc_detect_length_unit(entities):
  for _, (etype, args) in entities.items():
    if etype == "IFCCONVERSIONBASEDUNIT" and len(args) >= 3 and "LENGTHUNIT" in args[1].upper():
      uname = args[2].upper().strip("'\" ")
      if "FOOT" in uname or "FEET" in uname:
        return "ft"
      if "INCH" in uname:
        return "in"
  for _, (etype, args) in entities.items():
    if etype == "IFCSIUNIT" and len(args) >= 4 and "LENGTHUNIT" in args[1].upper():
      prefix = args[2].upper()
      if "MILLI" in prefix:
        return "mm"
      if "CENTI" in prefix:
        return "cm"
      return "m"
  return "m"


def _ifc_find_extrusions(entities, root_id):
  found = []
  queue = [root_id]
  visited = set()
  while queue:
    curr = queue.pop()
    if curr in visited or curr not in entities:
      continue
    visited.add(curr)
    etype, args = entities[curr]
    if etype == "IFCEXTRUDEDAREASOLID":
      found.append(curr)
      continue
    for arg in args:
      ref = _step_ref(arg)
      if ref is not None:
        queue.append(ref)
      else:
        for nested in _step_list(arg):
          nref = _step_ref(nested)
          if nref is not None:
            queue.append(nref)
  return found


def extract_ifc_primitives(ifc_path, *, default_unit=None):
  """Extracts OBB and Cylinder primitives from raw IFC STEP files with full placement chains."""
  text = Path(ifc_path).read_text(encoding="utf-8", errors="replace")
  entities = _step_scan_entities(text)
  unit = default_unit or _ifc_detect_length_unit(entities)
  placement_cache = {}
  product_types = {
      "IFCWALL", "IFCWALLSTANDARDCASE", "IFCSLAB", "IFCCOLUMN", "IFCBEAM",
      "IFCMEMBER", "IFCDOOR", "IFCWINDOW", "IFCROOF", "IFCPLATE",
      "IFCFOOTING", "IFCPILE", "IFCBUILDINGELEMENTPROXY", "IFCPIPEFITTING",
      "IFCPIPESEGMENT", "IFCDUCTSEGMENT", "IFCDUCTFITTING", "IFCCABLESEGMENT",
      "IFCCABLECARRIERSEGMENT", "IFCFLOWSEGMENT", "IFCFLOWFITTING",
  }
  primitives = []
  seen = set()

  for prod_id, (prod_type, prod_args) in sorted(entities.items()):
    if prod_type not in product_types:
      continue
    place_id = next(
        (
            _step_ref(arg)
            for arg in prod_args
            if _step_ref(arg) is not None
            and entities.get(_step_ref(arg), ("", []))[0] == "IFCLOCALPLACEMENT"
        ),
        None,
    )
    prod_mat = _ifc_placement_matrix(entities, place_id, placement_cache)
    for solid_id in _ifc_find_extrusions(entities, prod_id):
      key = (prod_id, solid_id)
      if key in seen:
        continue
      seen.add(key)
      s_args = entities[solid_id][1]
      prof_id = _step_ref(s_args[0]) if s_args else None
      pos_id = _step_ref(s_args[1]) if len(s_args) > 1 else None
      dir_id = _step_ref(s_args[2]) if len(s_args) > 2 else None
      depth = _step_real(s_args[3], 0.0) if len(s_args) > 3 else 0.0
      if depth <= 0:
        continue
      pos_mat, _ = _ifc_axis_placement(entities, pos_id)
      prof_mat = _mat4_identity()
      width, height = None, None
      radius = None
      profile_supported = False

      if prof_id is not None and prof_id in entities:
        ptype, pargs = entities[prof_id]
        if ptype == "IFCRECTANGLEPROFILEDEF" and len(pargs) >= 5:
          prof_mat, _ = _ifc_axis_placement(entities, _step_ref(pargs[2]))
          width = _step_real(pargs[3], 0.0)
          height = _step_real(pargs[4], 0.0)
          profile_supported = width > 0 and height > 0
        elif ptype in {"IFCCIRCLEPROFILEDEF", "IFCCIRCLEHOLLOWPROFILEDEF"} and len(pargs) >= 4:
          prof_mat, _ = _ifc_axis_placement(entities, _step_ref(pargs[2]))
          radius = _step_real(pargs[3], 0.0)
          profile_supported = radius > 0
        elif ptype in {"IFCISHAPEPROFILEDEF", "IFCLSHAPEPROFILEDEF", "IFCTSHAPEPROFILEDEF", "IFCUShapeProfileDef".upper()} and len(pargs) >= 5:
          prof_mat, _ = _ifc_axis_placement(entities, _step_ref(pargs[2]))
          width = _step_real(pargs[3], 0.0)
          height = _step_real(pargs[4], 0.0)
          profile_supported = width > 0 and height > 0
        elif ptype == "IFCARBITRARYCLOSEDPROFILEDEF" and len(pargs) >= 3:
          curve_id = _step_ref(pargs[2])
          if curve_id in entities and entities[curve_id][0] == "IFCPOLYLINE":
            pt_refs = _step_list(entities[curve_id][1][0]) if entities[curve_id][1] else []
            pts_2d = [_ifc_point(entities, _step_ref(r)) for r in pt_refs]
            if len(pts_2d) >= 3:
              xs = [pt[0] for pt in pts_2d]
              ys = [pt[1] for pt in pts_2d]
              width = max(xs) - min(xs)
              height = max(ys) - min(ys)
              cx, cy = 0.5 * (max(xs) + min(xs)), 0.5 * (max(ys) + min(ys))
              prof_mat = ((1.0, 0.0, 0.0, cx), (0.0, 1.0, 0.0, cy), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))
              profile_supported = width > 0 and height > 0

      if not profile_supported:
        # Never silently fabricate a 1.0 x 1.0 box for unsupported IFC profiles
        continue

      solid_base_mat = _mat4_mul(prod_mat, pos_mat)
      local_mat = _mat4_mul(solid_base_mat, prof_mat)
      ext_dir = _ifc_direction(entities, dir_id, (0.0, 0.0, 1.0))
      world_dir_raw = _mat4_vec(solid_base_mat, ext_dir)
      world_dir = _unit(world_dir_raw) if _norm(world_dir_raw) > 1e-14 else (0.0, 0.0, 1.0)

      p_start = _mat4_point(local_mat, (0.0, 0.0, 0.0))
      p_end = _add(p_start, _mul(world_dir, depth))
      center = _mul(_add(p_start, p_end), 0.5)
      prim_id = f"{prod_type}_{prod_id}_{solid_id}"

      if radius is not None:
        primitives.append({
            "id": prim_id,
            "kind": "cylinder",
            "unit": unit,
            "a": p_start,
            "b": p_end,
            "center": center,
            "axis": world_dir,
            "radius": abs(radius),
            "half_length": abs(depth) / 2.0,
            "source": str(ifc_path),
            "entity_id": solid_id,
            "product_id": prod_id,
        })
      else:
        x_raw = _mat4_vec(local_mat, (1.0, 0.0, 0.0))
        x_proj = _sub(x_raw, _mul(world_dir, _dot(x_raw, world_dir)))
        if _norm(x_proj) > 1e-12:
          x_ax = _unit(x_proj)
          y_ax = _unit(_cross(world_dir, x_ax))
        else:
          x_ax, y_ax, _ = _orthonormal_basis_from_z(world_dir)
        primitives.append({
            "id": prim_id,
            "kind": "obb",
            "unit": unit,
            "center": center,
            "axes": (x_ax, y_ax, world_dir),
            "half_lengths": (abs(width) / 2.0, abs(height) / 2.0, abs(depth) / 2.0),
            "source": str(ifc_path),
            "entity_id": solid_id,
            "product_id": prod_id,
        })
  return primitives


def _dxf_float(values, code, idx=0):
  entries = values.get(code, [])
  if idx >= len(entries):
    return 0.0
  try:
    return float(entries[idx])
  except ValueError:
    return 0.0


def extract_dxf_primitives(dxf_path, *, unit=None):
  """Extracts geometric primitives from ASCII DXF files."""
  path = Path(dxf_path)
  raw = path.read_bytes()
  if raw.startswith(b"AutoCAD Binary DXF"):
    raise ValueError("binary DXF is not supported by the standard-library bridge")
  lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
  pairs = []
  idx = 0
  while idx + 1 < len(lines):
    try:
      code = int(lines[idx].strip())
    except ValueError:
      idx += 2
      continue
    pairs.append((code, lines[idx + 1].rstrip()))
    idx += 2

  # Auto-detect $INSUNITS from HEADER if unit not explicitly supplied
  if unit is None:
    insunits_map = {"1": "in", "2": "ft", "4": "mm", "5": "cm", "6": "m"}
    unit = "m"
    for p_i, (c_code, c_val) in enumerate(pairs[:-1]):
      if c_code == 9 and c_val.strip().upper() == "$INSUNITS":
        nxt_code, nxt_val = pairs[p_i + 1]
        if nxt_code == 70 and nxt_val.strip() in insunits_map:
          unit = insunits_map[nxt_val.strip()]
        break

  primitives = []
  in_entities = False
  etype = None
  evalues = {}
  seq = 0

  def emit(cur_type, vals):
    nonlocal seq
    if cur_type == "LINE":
      seq += 1
      p0 = (_dxf_float(vals, 10), _dxf_float(vals, 20), _dxf_float(vals, 30))
      p1 = (_dxf_float(vals, 11), _dxf_float(vals, 21), _dxf_float(vals, 31))
      layer = (vals.get(8) or ["0"])[0].strip()
      primitives.append({
          "id": f"DXF_LINE_{seq}",
          "kind": "segment",
          "unit": unit,
          "layer": layer,
          "a": p0,
          "b": p1,
          "p0": p0,
          "p1": p1,
          "source": str(dxf_path),
      })
    elif cur_type == "LWPOLYLINE":
      xs = vals.get(10, [])
      ys = vals.get(20, [])
      elev = _dxf_float(vals, 38)
      pts = [
          (
              float(xs[i]) if i < len(xs) else 0.0,
              float(ys[i]) if i < len(ys) else 0.0,
              elev,
          )
          for i in range(len(xs))
      ]
      closed = int(_dxf_float(vals, 70)) & 1
      for i in range(max(0, len(pts) - 1 + closed)):
        seq += 1
        p0 = pts[i]
        p1 = pts[(i + 1) % len(pts)]
        primitives.append({
            "id": f"DXF_LWPOLY_{seq}",
            "kind": "segment",
            "unit": unit,
            "a": p0,
            "b": p1,
            "p0": p0,
            "p1": p1,
            "source": str(dxf_path),
        })
    elif cur_type == "CIRCLE":
      seq += 1
      c = (_dxf_float(vals, 10), _dxf_float(vals, 20), _dxf_float(vals, 30))
      r = abs(_dxf_float(vals, 40))
      primitives.append({
          "id": f"DXF_CIRCLE_{seq}",
          "kind": "capsule",
          "unit": unit,
          "a": c,
          "b": c,
          "radius": r,
          "source": str(dxf_path),
      })

  for code, val in pairs:
    uval = val.strip().upper()
    if code == 2 and uval == "ENTITIES":
      in_entities = True
      continue
    if code == 0:
      if uval == "SECTION":
        continue
      if uval == "ENTITIES":
        in_entities = True
        continue
      if val == "ENDSEC":
        if in_entities:
          emit(etype, evalues)
        etype = None
        evalues = {}
        in_entities = False
        continue
      if val == "EOF":
        break
      if in_entities:
        emit(etype, evalues)
        etype = val.upper()
        evalues = {}
      continue
    if in_entities and etype is not None:
      evalues.setdefault(code, []).append(val)

  if in_entities:
    emit(etype, evalues)
  return primitives
