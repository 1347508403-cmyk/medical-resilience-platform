"""Small LP-file interface to the installed Gurobi CLI; no licensed API bundle.

All variable names are generated internally. Paths/parameters are never passed
through a shell. A feasible incumbent is required; timeout is not optimality.
"""
import os
import re
import shutil
import subprocess
import time
import math
from pathlib import Path


def solver_path():
    home = os.environ.get('GUROBI_HOME')
    candidates = [shutil.which('gurobi_cl')]
    if home:
        candidates.extend(str(Path(home)/'bin'/name) for name in ('gurobi_cl.exe', 'gurobi_cl'))
    candidates.append(r'C:\gurobi1300\win64\bin\gurobi_cl.exe')
    return next((str(p) for p in candidates if p and Path(p).is_file()), None)


class LinearModel:
    def __init__(self):
        self.objective = []
        self.constraints = []
        self.bounds = []
        self.binaries = []
        self.integers = []
        self.counter = 0

    def var(self, prefix='x', upper=None, integer=False, binary=False):
        name = f'{prefix}_{self.counter}'
        self.counter += 1
        if binary:
            self.binaries.append(name)
        elif integer:
            self.integers.append(name)
        if upper is not None:
            self.bounds.append(f' 0 <= {name} <= {float(upper):.12g}')
        return name

    @staticmethod
    def expr(terms):
        terms = [(float(c), v) for c, v in terms if abs(float(c)) > 1e-14]
        return ' '.join(f'{"+" if c >= 0 else "-"} {abs(c):.12g} {v}' for c, v in terms) or '0'

    def constrain(self, terms, relation, rhs):
        self.constraints.append(f' c{len(self.constraints)}: {self.expr(terms)} {relation} {float(rhs):.12g}')

    def write(self, path):
        parts = ['Maximize', ' obj: ' + self.expr(self.objective), 'Subject To', *self.constraints,
                 'Bounds', *self.bounds]
        if self.binaries:
            parts.extend(['Binary', ' '.join(self.binaries)])
        if self.integers:
            parts.extend(['General', ' '.join(self.integers)])
        parts.append('End')
        Path(path).write_text('\n'.join(parts) + '\n', encoding='utf-8')

    def solve(self, folder, seconds=120, mip_gap=.005, start=None):
        executable = solver_path()
        if not executable:
            raise ValueError('未找到 Gurobi 求解器，请选择 GA 遗传算法，或安装 Gurobi 并配置有效许可')
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.write(folder / 'model.lp')
        solution = folder / 'solution.sol'
        if solution.exists():
            solution.unlink()
        command = [executable, f'TimeLimit={int(seconds)}', 'Threads=4',
                   f'MIPGap={float(mip_gap):.12g}', 'ResultFile=solution.sol', 'LogFile=solver.log']
        if start:
            (folder/'start.mst').write_text('\n'.join(f'{v} {float(value):.12g}' for v,value in start.items())+'\n', encoding='utf-8')
            command.append('InputFile=start.mst')
        started = time.monotonic(); timed_out = False
        try:
            completed = subprocess.run(command + ['model.lp'],
                cwd=folder, capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=int(seconds) + 60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            log = completed.stdout + '\n' + completed.stderr
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            def decoded(value):
                return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else value or ''
            log = decoded(exc.stdout) + '\n' + decoded(exc.stderr)
        (folder / 'solver-console.txt').write_text(log, encoding='utf-8')
        if not solution.is_file():
            reason = '约束不可行' if 'infeasible' in log.lower() else 'Gurobi 未输出可行解；请检查许可、资源与时间设置，或选择 GA 遗传算法'
            raise ValueError(reason)
        values = {}
        for line in solution.read_text(encoding='utf-8').splitlines():
            if line and not line.startswith('#'):
                key, value = line.split()
                values[key] = float(value)
        optimal = 'Optimal solution found' in log or 'Optimal objective' in log
        if not values or any(not math.isfinite(v) for v in values.values()):
            raise ValueError('Gurobi 输出为空或包含无效数值')
        matches = re.findall(r'Best objective ([\d.eE+\-]+), best bound ([\d.eE+\-]+), gap ([\d.]+)%', log)
        gap = float(matches[-1][2])/100 if matches else None
        reason = ('process_timeout' if timed_out else 'optimality_tolerance' if optimal else
                  'time_limit' if 'Time limit reached' in log else 'solver_stopped')
        info = dict(name='Gurobi', algorithm='gurobi', status='optimal_with_tolerance' if optimal else 'feasible_incumbent',
                    mip_gap=gap, target_mip_gap=float(mip_gap), termination_reason=reason,
                    elapsed_seconds=time.monotonic()-started,
                    objective=sum(float(c)*values.get(v,0) for c,v in self.objective),
                    best_bound=float(matches[-1][1]) if matches else None,
                    time_limit_seconds=int(seconds), variables=self.counter, constraints=len(self.constraints))
        return values, info
