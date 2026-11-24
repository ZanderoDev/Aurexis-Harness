"""Tool 5: Stdlib numerical, interpolation, Student-t statistics, and LP solver."""

from __future__ import annotations

import math
from typing import Any, Callable

from ._common import finite_float, make_result, positive_float


# ---------------------------------------------------------------------------
# Linear Algebra (Gaussian elimination with partial pivoting + condition est.)
# ---------------------------------------------------------------------------


def solve_linear_system(
    matrix: list[list[float]], rhs: list[float], *, pivot_tol: float = 1e-14
) -> tuple[list[float], float, float | None]:
  """Solves Ax = b using Gaussian elimination with partial pivoting.

  Returns (solution, relative_residual, inf_condition_estimate).
  """
  n = len(rhs)
  if n == 0 or len(matrix) != n or any(len(row) != n for row in matrix):
    raise ValueError("A must be a non-empty square matrix matching len(b)")
  A = [[finite_float(v, "A") for v in row] for row in matrix]
  b = [finite_float(v, "b") for v in rhs]

  norm_a = max(math.fsum(abs(v) for v in row) for row in A)
  if norm_a == 0.0:
    raise ValueError("Zero matrix is singular")

  aug = [A[i] + [b[i]] for i in range(n)]
  for col in range(n):
    pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
    if abs(aug[pivot][col]) <= pivot_tol * norm_a:
      raise ValueError("Matrix is singular or nearly singular")
    if pivot != col:
      aug[col], aug[pivot] = aug[pivot], aug[col]
    piv_val = aug[col][col]
    for r in range(col + 1, n):
      factor = aug[r][col] / piv_val
      aug[r][col] = 0.0
      for c in range(col + 1, n + 1):
        aug[r][c] -= factor * aug[col][c]

  x = [0.0] * n
  for r in range(n - 1, -1, -1):
    s = math.fsum(aug[r][c] * x[c] for c in range(r + 1, n))
    x[r] = (aug[r][n] - s) / aug[r][r]

  # Residual ||Ax - b||_inf / (||A||_inf ||x||_inf + ||b||_inf)
  res = [
      abs(math.fsum(A[i][j] * x[j] for j in range(n)) - b[i]) for i in range(n)
  ]
  norm_r = max(res)
  norm_x = max(abs(v) for v in x)
  norm_b = max(abs(v) for v in b)
  denom = norm_a * norm_x + norm_b
  rel_res = norm_r / denom if denom > 0.0 else 0.0

  # Exact infinity-norm condition number for small matrices (n <= 60)
  cond_est: float | None = None
  if n <= 60:
    try:
      inv_norm = 0.0
      for col_idx in range(n):
        e = [1.0 if i == col_idx else 0.0 for i in range(n)]
        aug_inv = [A[i] + [e[i]] for i in range(n)]
        for col in range(n):
          piv = max(range(col, n), key=lambda r: abs(aug_inv[r][col]))
          aug_inv[col], aug_inv[piv] = aug_inv[piv], aug_inv[col]
          pv = aug_inv[col][col]
          for r in range(col + 1, n):
            fac = aug_inv[r][col] / pv
            for c in range(col + 1, n + 1):
              aug_inv[r][c] -= fac * aug_inv[col][c]
        col_vec = [0.0] * n
        for r in range(n - 1, -1, -1):
          s = math.fsum(aug_inv[r][c] * col_vec[c] for c in range(r + 1, n))
          col_vec[r] = (aug_inv[r][n] - s) / aug_inv[r][r]
        inv_norm = max(inv_norm, math.fsum(abs(v) for v in col_vec))
      cond_est = norm_a * inv_norm
    except Exception:
      cond_est = None

  return x, rel_res, cond_est


# ---------------------------------------------------------------------------
# Brent Root Finding
# ---------------------------------------------------------------------------


def brent_root(
    func: Callable[[float], float],
    a: float,
    b: float,
    *,
    tol: float = 1e-12,
    max_iter: int = 200,
) -> tuple[float, float, int]:
  """Finds a root of f(x)=0 on [a, b] where f(a)*f(b) <= 0 using Brent's method."""
  a = finite_float(a, "a")
  b = finite_float(b, "b")
  fa = finite_float(func(a), "f(a)")
  fb = finite_float(func(b), "f(b)")
  if fa == 0.0:
    return a, 0.0, 0
  if fb == 0.0:
    return b, 0.0, 0
  if fa * fb > 0.0:
    raise ValueError(f"Root is not bracketed: f({a})={fa}, f({b})={fb}")

  if abs(fa) < abs(fb):
    a, b = b, a
    fa, fb = fb, fa

  c, fc = a, fa
  d = b - a
  mflag = True

  for iteration in range(1, max_iter + 1):
    if fb == 0.0 or abs(b - a) <= tol * max(1.0, abs(b)):
      return b, fb, iteration

    if fa != fc and fb != fc:
      # Inverse quadratic interpolation
      s = (
          a * fb * fc / ((fa - fb) * (fa - fc))
          + b * fa * fc / ((fb - fa) * (fb - fc))
          + c * fa * fb / ((fc - fa) * (fc - fb))
      )
    else:
      # Secant
      s = b - fb * (b - a) / (fb - fa)

    lo_cond = (3.0 * a + b) / 4.0
    if lo_cond > b:
      lo_cond, hi_cond = b, lo_cond
    else:
      hi_cond = b

    cond1 = not (lo_cond < s < hi_cond)
    cond2 = mflag and abs(s - b) >= abs(b - c) / 2.0
    cond3 = (not mflag) and abs(s - b) >= abs(c - d) / 2.0
    cond4 = mflag and abs(b - c) < tol
    cond5 = (not mflag) and abs(c - d) < tol

    if cond1 or cond2 or cond3 or cond4 or cond5:
      s = 0.5 * (a + b)
      mflag = True
    else:
      mflag = False

    fs = finite_float(func(s), "f(s)")
    d = c
    c, fc = b, fb
    if fa * fs < 0.0:
      b, fb = s, fs
    else:
      a, fa = s, fs
    if abs(fa) < abs(fb):
      a, b = b, a
      fa, fb = fb, fa

  raise RuntimeError("Brent root finder did not converge within max_iter")


# ---------------------------------------------------------------------------
# 1D Interpolation (linear, log_log, monotone cubic Hermite / PCHIP)
# ---------------------------------------------------------------------------


def interp1d(
    xs: list[float],
    ys: list[float],
    x_query: float,
    *,
    method: str = "linear",
    allow_extrapolation: bool = False,
) -> float:
  if len(xs) != len(ys) or len(xs) < 2:
    raise ValueError("xs and ys must have identical length >= 2")
  pairs = sorted(
      zip(
          [finite_float(v, "x") for v in xs],
          [finite_float(v, "y") for v in ys],
      ),
      key=lambda p: p[0],
  )
  sx = [p[0] for p in pairs]
  sy = [p[1] for p in pairs]
  for i in range(len(sx) - 1):
    if sx[i + 1] <= sx[i]:
      raise ValueError("xs must contain strictly distinct values")

  xq = finite_float(x_query, "x_query")
  if not allow_extrapolation:
    # Snap IEEE-754 ULP rounding noise at table endpoints without allowing true extrapolation
    end_tol = 1e-12 * max(sx[-1] - sx[0], abs(sx[0]), abs(sx[-1]))
    if sx[0] - end_tol <= xq < sx[0]:
      xq = sx[0]
    elif sx[-1] < xq <= sx[-1] + end_tol:
      xq = sx[-1]
    if xq < sx[0] or xq > sx[-1]:
      raise ValueError(
          f"x_query={xq} outside table range [{sx[0]}, {sx[-1]}] "
          "(extrapolation disabled)"
      )

  if method == "log_log":
    if any(v <= 0 for v in sx) or any(v <= 0 for v in sy) or xq <= 0:
      raise ValueError("log_log interpolation requires strictly positive x and y")
    val = interp1d(
        [math.log(v) for v in sx],
        [math.log(v) for v in sy],
        math.log(xq),
        method="linear",
        allow_extrapolation=allow_extrapolation,
    )
    return math.exp(val)

  # Find interval index i such that sx[i] <= xq <= sx[i+1]
  if xq <= sx[0]:
    i = 0
  elif xq >= sx[-1]:
    i = len(sx) - 2
  else:
    lo, hi = 0, len(sx) - 1
    while hi - lo > 1:
      mid = (lo + hi) // 2
      if sx[mid] <= xq:
        lo = mid
      else:
        hi = mid
    i = lo

  if method == "linear":
    t = (xq - sx[i]) / (sx[i + 1] - sx[i])
    return sy[i] + t * (sy[i + 1] - sy[i])

  if method == "pchip":
    # Fritsch-Carlson monotone piecewise cubic Hermite interpolation
    n = len(sx)
    h = [sx[k + 1] - sx[k] for k in range(n - 1)]
    delta = [(sy[k + 1] - sy[k]) / h[k] for k in range(n - 1)]
    m = [0.0] * n
    if n == 2:
      m[0] = m[1] = delta[0]
    else:
      for k in range(1, n - 1):
        if delta[k - 1] * delta[k] <= 0.0:
          m[k] = 0.0
        else:
          w1 = 2.0 * h[k] + h[k - 1]
          w2 = h[k] + 2.0 * h[k - 1]
          m[k] = (w1 + w2) / (w1 / delta[k - 1] + w2 / delta[k])
      # Endpoints (non-centered three-point shape-preserving)
      m0 = ((2.0 * h[0] + h[1]) * delta[0] - h[0] * delta[1]) / (h[0] + h[1])
      if m0 * delta[0] <= 0.0:
        m0 = 0.0
      elif delta[0] * delta[1] < 0.0 and abs(m0) > abs(3.0 * delta[0]):
        m0 = 3.0 * delta[0]
      m[0] = m0

      mn = (
          (2.0 * h[-1] + h[-2]) * delta[-1] - h[-1] * delta[-2]
      ) / (h[-1] + h[-2])
      if mn * delta[-1] <= 0.0:
        mn = 0.0
      elif delta[-1] * delta[-2] < 0.0 and abs(mn) > abs(3.0 * delta[-1]):
        mn = 3.0 * delta[-1]
      m[-1] = mn

    hi = h[i]
    t = (xq - sx[i]) / hi
    h00 = (2.0 * t**3) - (3.0 * t**2) + 1.0
    h10 = (t**3) - (2.0 * t**2) + t
    h01 = (-2.0 * t**3) + (3.0 * t**2)
    h11 = (t**3) - (t**2)
    return h00 * sy[i] + h10 * hi * m[i] + h01 * sy[i + 1] + h11 * hi * m[i + 1]

  raise ValueError(f"Unsupported interpolation method: {method!r}")


# ---------------------------------------------------------------------------
# Exact Student-t CDF and Inverse CDF (Regularized Incomplete Beta, stdlib)
# ---------------------------------------------------------------------------


def _betacf(a: float, b: float, x: float) -> float:
  """Modified Lentz continued fraction for regularized incomplete beta I_x(a, b)."""
  max_it = 300
  eps = 3.0e-14
  fpmin = 1.0e-300
  qab = a + b
  qap = a + 1.0
  qam = a - 1.0
  c = 1.0
  d = 1.0 - qab * x / qap
  if abs(d) < fpmin:
    d = fpmin
  d = 1.0 / d
  h = d
  for m in range(1, max_it + 1):
    m2 = 2 * m
    aa = m * (b - m) * x / ((qam + m2) * (a + m2))
    d = 1.0 + aa * d
    if abs(d) < fpmin:
      d = fpmin
    c = 1.0 + aa / c
    if abs(c) < fpmin:
      c = fpmin
    d = 1.0 / d
    h *= d * c
    aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
    d = 1.0 + aa * d
    if abs(d) < fpmin:
      d = fpmin
    c = 1.0 + aa / c
    if abs(c) < fpmin:
      c = fpmin
    d = 1.0 / d
    delta = d * c
    h *= delta
    if abs(delta - 1.0) < eps:
      break
  return h


def betainc(a: float, b: float, x: float) -> float:
  if x <= 0.0:
    return 0.0
  if x >= 1.0:
    return 1.0
  bt = math.exp(
      math.lgamma(a + b)
      - math.lgamma(a)
      - math.lgamma(b)
      + a * math.log(x)
      + b * math.log(1.0 - x)
  )
  if x < (a + 1.0) / (a + b + 2.0):
    return bt * _betacf(a, b, x) / a
  return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_cdf(t: float, df: float) -> float:
  t = finite_float(t, "t")
  df = positive_float(df, "df")
  if t == 0.0:
    return 0.5
  x = df / (df + t * t)
  ib = betainc(0.5 * df, 0.5, x)
  return 1.0 - 0.5 * ib if t > 0.0 else 0.5 * ib


def student_t_inv_cdf(p: float, df: float) -> float:
  """Exact inverse CDF of Student-t distribution for p in (0, 1), df > 0."""
  p = finite_float(p, "p")
  df = positive_float(df, "df")
  if not (0.0 < p < 1.0):
    raise ValueError("p must lie strictly in (0, 1)")
  if abs(p - 0.5) < 1e-15:
    return 0.0
  sign = 1.0 if p > 0.5 else -1.0
  target = p if p > 0.5 else 1.0 - p
  hi = 1.0
  while student_t_cdf(hi, df) < target:
    hi *= 2.0
    if hi > 1e9:
      break
  root, _, _ = brent_root(lambda val: student_t_cdf(val, df) - target, 0.0, hi, tol=1e-12)
  return sign * root


# ---------------------------------------------------------------------------
# Numerical Integration (Composite Simpson on tabulated points)
# ---------------------------------------------------------------------------


def integrate_tabulated(xs: list[float], ys: list[float]) -> float:
  """Trapezoidal integration on arbitrary strictly increasing xs."""
  if len(xs) != len(ys) or len(xs) < 2:
    raise ValueError("xs and ys must have identical length >= 2")
  x_vals = [finite_float(v, "x") for v in xs]
  y_vals = [finite_float(v, "y") for v in ys]
  for i in range(len(x_vals) - 1):
    if x_vals[i + 1] <= x_vals[i]:
      raise ValueError("xs must be strictly increasing")
  return math.fsum(
      0.5 * (y_vals[i] + y_vals[i + 1]) * (x_vals[i + 1] - x_vals[i])
      for i in range(len(x_vals) - 1)
  )


# ---------------------------------------------------------------------------
# Two-Phase Simplex Linear Program Solver (min c^T x s.t. A_ub x <= b_ub, x >= 0)
# ---------------------------------------------------------------------------


def solve_lp_simplex(
    c: list[float],
    a_ub: list[list[float]],
    b_ub: list[float],
    *,
    max_iter: int = 2000,
) -> dict[str, Any]:
  """Solves min c^T x subject to A_ub x <= b_ub, x >= 0 via Two-Phase Simplex (Bland's rule)."""
  n = len(c)
  m = len(b_ub)
  if n == 0 or len(a_ub) != m or any(len(row) != n for row in a_ub):
    raise ValueError("Dimension mismatch in LP inputs")

  c_vec = [finite_float(v, "c") for v in c]
  A = [[finite_float(v, "A_ub") for v in row] for row in a_ub]
  b = [finite_float(v, "b_ub") for v in b_ub]

  # Build Phase 1 / Phase 2 tableau with slack/surplus + artificial variables
  # Flip rows with b[i] < 0 so RHS >= 0
  signs = []
  for i in range(m):
    if b[i] < 0.0:
      A[i] = [-v for v in A[i]]
      b[i] = -b[i]
      signs.append(-1)  # >= constraint -> needs surplus (-1) and artificial (+1)
    else:
      signs.append(1)  # <= constraint -> slack (+1)

  art_indices = [i for i, s in enumerate(signs) if s == -1]
  n_art = len(art_indices)
  total_vars = n + m + n_art
  rhs_col = total_vars

  tableau = [[0.0] * (total_vars + 1) for _ in range(m + 1)]
  basis = [0] * m
  art_col_map: dict[int, int] = {}
  next_art = n + m

  for i in range(m):
    for j in range(n):
      tableau[i][j] = A[i][j]
    tableau[i][n + i] = float(signs[i])
    tableau[i][rhs_col] = b[i]
    if signs[i] == 1:
      basis[i] = n + i
    else:
      tableau[i][next_art] = 1.0
      basis[i] = next_art
      art_col_map[i] = next_art
      next_art += 1

  def pivot(row_idx: int, col_idx: int) -> None:
    piv = tableau[row_idx][col_idx]
    for j in range(len(tableau[row_idx])):
      tableau[row_idx][j] /= piv
    for r in range(len(tableau)):
      if r == row_idx:
        continue
      fac = tableau[r][col_idx]
      if fac != 0.0:
        for j in range(len(tableau[r])):
          tableau[r][j] -= fac * tableau[row_idx][j]
    basis[row_idx] = col_idx

  def run_simplex(active_cols: int) -> str:
    for _ in range(max_iter):
      # Bland's rule: smallest index with negative reduced cost
      enter = next(
          (j for j in range(active_cols) if tableau[m][j] < -1e-10),
          None,
      )
      if enter is None:
        return "optimal"
      leave = None
      best_ratio = float("inf")
      for i in range(m):
        coeff = tableau[i][enter]
        if coeff > 1e-12:
          ratio = tableau[i][rhs_col] / coeff
          if ratio < best_ratio - 1e-12 or (
              abs(ratio - best_ratio) <= 1e-12
              and (leave is None or basis[i] < basis[leave])
          ):
            best_ratio = ratio
            leave = i
      if leave is None:
        return "unbounded"
      pivot(leave, enter)
    return "iteration_limit"

  # Phase 1 if artificial variables exist
  if n_art > 0:
    for j in range(total_vars + 1):
      tableau[m][j] = 0.0
    for col in art_col_map.values():
      tableau[m][col] = 1.0
    for i in art_col_map:
      for j in range(total_vars + 1):
        tableau[m][j] -= tableau[i][j]
    st1 = run_simplex(total_vars)
    if st1 != "optimal" or -tableau[m][rhs_col] > 1e-7:
      return {"status": "infeasible", "x": None, "objective": None}
    # Pivot out any artificial still in basis
    for i in range(m):
      if basis[i] >= n + m:
        col_cand = next(
            (j for j in range(n + m) if abs(tableau[i][j]) > 1e-10),
            None,
        )
        if col_cand is not None:
          pivot(i, col_cand)

  # Phase 2 objective
  for j in range(total_vars + 1):
    tableau[m][j] = 0.0
  for j in range(n):
    tableau[m][j] = c_vec[j]
  for i in range(m):
    cb = c_vec[basis[i]] if basis[i] < n else 0.0
    if cb != 0.0:
      for j in range(n + m):
        tableau[m][j] -= cb * tableau[i][j]
      tableau[m][rhs_col] -= cb * tableau[i][rhs_col]

  st2 = run_simplex(n + m)
  if st2 != "optimal":
    return {"status": st2, "x": None, "objective": None}

  x = [0.0] * n
  for i in range(m):
    if basis[i] < n:
      x[basis[i]] = max(0.0, tableau[i][rhs_col])
  obj = math.fsum(c_vec[j] * x[j] for j in range(n))
  return {"status": "optimal", "x": x, "objective": obj}


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Multi-Item Discrete Catalog Optimizer (for O' cost minimization under G=1)
# ---------------------------------------------------------------------------


def optimize_catalog(payload: dict[str, Any]) -> dict[str, Any]:
  """Selects one feasible catalog option per item to minimize total cost subject to:
  - optional global resource limits (sum_i res[i][opt][k] <= limit[k])
  - optional cardinality limit on distinct SKU tags (e.g. max 5 cable sizes above #1 AWG).
  """
  items = list(payload.get("items") or [])
  if not items:
    raise ValueError("items must be non-empty")
  global_limits = {str(k): finite_float(v, f"global_limits.{k}") for k, v in (payload.get("global_limits") or {}).items()}
  max_distinct_skus = payload.get("max_distinct_skus")
  max_distinct = int(max_distinct_skus) if max_distinct_skus is not None else None
  sku_filter_group = payload.get("cardinality_group")  # only count SKUs where option.get("group") == sku_filter_group if set

  # Filter feasible options per item & sort by ascending cost
  feas_items: list[tuple[str, list[dict[str, Any]]]] = []
  for idx, it in enumerate(items):
    iid = str(it.get("id", f"item_{idx + 1}"))
    opts = [
        o for o in (it.get("options") or [])
        if o.get("feasible", True) is True
    ]
    if not opts:
      return {"status": "infeasible", "reason": f"No feasible catalog option for item {iid}", "selected": {}}
    opts.sort(key=lambda o: finite_float(o["cost"], f"{iid}.cost"))
    feas_items.append((iid, opts))

  def sku_key(opt: dict[str, Any]) -> str | None:
    if sku_filter_group is not None and opt.get("group") != sku_filter_group:
      return None
    s = opt.get("sku")
    return str(s) if s is not None else None

  def eval_assignment(choice: list[int]) -> tuple[bool, float, dict[str, float], int]:
    total_cost = 0.0
    res_used = {k: 0.0 for k in global_limits}
    skus: set[str] = set()
    for i, opt_idx in enumerate(choice):
      opt = feas_items[i][1][opt_idx]
      total_cost += float(opt["cost"])
      r_map = opt.get("resources") or {}
      for k in global_limits:
        res_used[k] += float(r_map.get(k, 0.0))
      sk = sku_key(opt)
      if sk is not None:
        skus.add(sk)
    ok_res = all(res_used[k] <= global_limits[k] + 1e-9 for k in global_limits)
    ok_card = max_distinct is None or len(skus) <= max_distinct
    return (ok_res and ok_card), total_cost, res_used, len(skus)

  # Baseline: cheapest per item
  choice = [0] * len(feas_items)
  naive_cost = sum(float(opts[-1]["cost"]) for _, opts in feas_items)

  # Repair cardinality violation greedily by consolidating least-cost-penalty SKUs
  ok, best_cost, res_used, distinct_cnt = eval_assignment(choice)
  if not ok and max_distinct is not None and distinct_cnt > max_distinct:
    # Collect all candidate SKUs sorted by frequency and average cost
    all_skus = sorted({sku_key(o) for _, opts in feas_items for o in opts if sku_key(o) is not None})
    # Try iterative SKU elimination: drop the SKU whose replacement adds minimal cost
    active_skus = {sku_key(feas_items[i][1][choice[i]]) for i in range(len(feas_items))}
    active_skus.discard(None)
    while len(active_skus) > max_distinct:
      best_drop = None
      best_drop_choice = None
      best_drop_cost = float("inf")
      for drop_sku in sorted(active_skus):
        cand_choice = list(choice)
        possible = True
        for i, (_, opts) in enumerate(feas_items):
          if sku_key(opts[cand_choice[i]]) == drop_sku:
            # Find cheapest option whose sku is either None or in active_skus - {drop_sku}
            rep_idx = next(
                (
                    k for k, o in enumerate(opts)
                    if sku_key(o) is None or (sku_key(o) in active_skus and sku_key(o) != drop_sku)
                ),
                None,
            )
            if rep_idx is None:
              possible = False
              break
            cand_choice[i] = rep_idx
        if possible:
          c_val = sum(float(feas_items[i][1][cand_choice[i]]["cost"]) for i in range(len(feas_items)))
          if c_val < best_drop_cost:
            best_drop_cost = c_val
            best_drop = drop_sku
            best_drop_choice = cand_choice
      if best_drop is None or best_drop_choice is None:
        break
      active_skus.remove(best_drop)
      choice = best_drop_choice

  # Repair global resource violations via greedy ratio swap
  for _ in range(len(feas_items) * 4):
    ok, cur_cost, res_used, distinct_cnt = eval_assignment(choice)
    if ok:
      break
    over_keys = [k for k in global_limits if res_used[k] > global_limits[k] + 1e-9]
    if not over_keys:
      break
    best_move = None
    best_score = float("inf")
    for i, (_, opts) in enumerate(feas_items):
      cur_o = opts[choice[i]]
      cur_res = cur_o.get("resources") or {}
      for k_idx, cand_o in enumerate(opts):
        if k_idx == choice[i]:
          continue
        cand_res = cand_o.get("resources") or {}
        reduction = sum(max(0.0, float(cur_res.get(ok_k, 0.0)) - float(cand_res.get(ok_k, 0.0))) for ok_k in over_keys)
        if reduction <= 1e-12:
          continue
        dcost = float(cand_o["cost"]) - float(cur_o["cost"])
        score = dcost / reduction
        if score < best_score:
          best_score = score
          best_move = (i, k_idx)
    if best_move is None:
      break
    choice[best_move[0]] = best_move[1]

  # Local 1-swap polish keeping feasibility
  ok, best_cost, res_used, distinct_cnt = eval_assignment(choice)
  if ok:
    improved = True
    while improved:
      improved = False
      for i, (_, opts) in enumerate(feas_items):
        orig = choice[i]
        for k_idx in range(len(opts)):
          if k_idx == orig:
            continue
          choice[i] = k_idx
          c_ok, c_cost, _, _ = eval_assignment(choice)
          if c_ok and c_cost < best_cost - 1e-9:
            best_cost = c_cost
            orig = k_idx
            improved = True
          else:
            choice[i] = orig

  ok, final_cost, res_used, distinct_cnt = eval_assignment(choice)
  if not ok:
    return {
        "status": "infeasible",
        "reason": "Could not satisfy global resource or cardinality constraints",
        "resources_used": res_used,
        "distinct_sku_count": distinct_cnt,
    }

  selected = {
      feas_items[i][0]: {
          "option_id": feas_items[i][1][choice[i]].get("id", str(choice[i])),
          "sku": feas_items[i][1][choice[i]].get("sku"),
          "cost": float(feas_items[i][1][choice[i]]["cost"]),
      }
      for i in range(len(feas_items))
  }
  return {
      "status": "optimal_heuristic_feasible",
      "total_cost": final_cost,
      "naive_max_cost": naive_cost,
      "savings_vs_naive_pct": (100.0 * (naive_cost - final_cost) / naive_cost) if naive_cost > 0 else 0.0,
      "distinct_sku_count": distinct_cnt,
      "resources_used": res_used,
      "selected": selected,
  }

# CLI Dispatch
# ---------------------------------------------------------------------------


def dispatch(op: str, payload: dict[str, Any]) -> dict[str, Any]:
  try:
    if op == "solve_linear":
      x, rel_res, cond = solve_linear_system(payload["A"], payload["b"])
      warn = []
      status = "pass"
      if cond is not None and cond > 1e12:
        status = "indeterminate"
        warn.append(f"Ill-conditioned linear system: cond_inf={cond:.3e}")
      if rel_res > 1e-7:
        status = "indeterminate"
        warn.append(f"Elevated relative residual: {rel_res:.3e}")
      return make_result(
          tool="math_core",
          op=op,
          status=status,
          data={"x": x, "relative_residual": rel_res, "cond_inf": cond},
          validity_warnings=warn,
      )
    if op == "interp1d":
      method = str(payload.get("method", "linear"))
      allow_extrap = bool(payload.get("allow_extrapolation", False))
      y = interp1d(
          payload["xs"],
          payload["ys"],
          payload["x_query"],
          method=method,
          allow_extrapolation=allow_extrap,
      )
      return make_result(
          tool="math_core",
          op=op,
          status="pass",
          data={"x_query": float(payload["x_query"]), "y": y, "method": method},
          validity_warnings=["Extrapolation enabled"] if allow_extrap else [],
      )
    if op == "student_t":
      df = positive_float(payload["df"], "df")
      if "p" in payload:
        t_val = student_t_inv_cdf(payload["p"], df)
        return make_result(
            tool="math_core",
            op=op,
            status="pass",
            data={"df": df, "p": float(payload["p"]), "t_critical": t_val},
        )
      t_val = finite_float(payload["t"], "t")
      cdf = student_t_cdf(t_val, df)
      return make_result(
          tool="math_core",
          op=op,
          status="pass",
          data={"df": df, "t": t_val, "cdf": cdf, "two_tailed_p": 2.0 * min(cdf, 1.0 - cdf)},
      )
    if op == "integrate":
      area = integrate_tabulated(payload["xs"], payload["ys"])
      return make_result(
          tool="math_core",
          op=op,
          status="pass",
          data={"integral": area},
      )
    if op == "lp_simplex":
      res = solve_lp_simplex(payload["c"], payload["A_ub"], payload["b_ub"])
      st = "pass" if res["status"] == "optimal" else "fail"
      return make_result(tool="math_core", op=op, status=st, data=res)
    if op == "optimize_catalog":
      res = optimize_catalog(payload)
      st = "pass" if res["status"] == "optimal_heuristic_feasible" else "fail"
      return make_result(tool="math_core", op=op, status=st, data=res)
    raise ValueError(f"Unknown math_core op: {op}")
  except Exception as exc:
    return make_result(tool="math_core", op=op, status="fail", data={"error": str(exc)})


SCHEMAS: dict[str, dict[str, Any]] = {
    "solve_linear": {
        "description": "Solve square linear system Ax = b with partial pivoting and condition-number check.",
        "input": {"A": "list[list[float]]", "b": "list[float]"},
        "output": "status=pass|fail|indeterminate, x, relative_residual, cond_inf",
    },
    "interp1d": {
        "description": "1D table interpolation (linear, log_log, or shape-preserving pchip). Extrapolation rejected by default.",
        "input": {"xs": "list[float]", "ys": "list[float]", "x_query": "float", "method": "linear|log_log|pchip", "allow_extrapolation": "bool"},
        "output": "status=pass|fail, y",
    },
    "student_t": {
        "description": "Exact Student-t CDF or inverse CDF (critical t-value) via regularized incomplete beta.",
        "input": {"df": "float > 0", "p": "optional float in (0,1)", "t": "optional float"},
        "output": "status=pass, t_critical or cdf & two_tailed_p",
    },
    "integrate": {
        "description": "Trapezoidal integration over tabulated strictly increasing (xs, ys).",
        "input": {"xs": "list[float]", "ys": "list[float]"},
        "output": "status=pass, integral",
    },
    "optimize_catalog": {
        "description": "Multi-item discrete catalog cost minimization under G=1 feasibility, global resource caps, and max distinct SKU cardinality limits.",
        "input": {"items": [{"id": "str", "options": [{"id": "str", "sku": "str", "cost": "float", "feasible": "bool", "resources": "optional dict"}]}], "global_limits": "optional dict", "max_distinct_skus": "optional int"},
        "output": "status=pass|fail, total_cost, distinct_sku_count, selected",
    },
    "lp_simplex": {
        "description": "Two-Phase Simplex LP solver: minimize c^T x subject to A_ub x <= b_ub, x >= 0.",
        "input": {"c": "list[float]", "A_ub": "list[list[float]]", "b_ub": "list[float]"},
        "output": "status=pass|fail, x, objective",
    },
}
