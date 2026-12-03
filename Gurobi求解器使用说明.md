# 在医疗平台中使用本机 Gurobi

如果运行平台的 Windows 电脑已安装 Gurobi Optimizer，且启动平台的账户拥有有效许可，就可以在“韧性提升”中直接调用本机的 `gurobi_cl.exe`，求解灾前加固、灾中应急和灾后恢复方案。便携包通过命令行调用现有安装，无需在内置 Python 中安装 `gurobipy`。

## 确认平台能找到求解器

在解压后的平台根目录打开 PowerShell，运行以下命令。它调用平台自身的检测逻辑，输出实际将使用的求解器路径。

```powershell
.\runtime\python\python.exe -B -X utf8 -c "from backend.medical_linear_solver import solver_path; print(solver_path() or '未找到 Gurobi')"
```

平台优先查找 `PATH` 中的 `gurobi_cl`，其次查找 `GUROBI_HOME\bin\gurobi_cl.exe`，最后检查兼容路径 `C:\gurobi1300\win64\bin\gurobi_cl.exe`。若显示“未找到 Gurobi”，可将已安装版本的 `bin` 目录加入 Windows 用户环境变量 `PATH`，或将 `GUROBI_HOME` 指向包含该 `bin` 的目录。更改环境变量后，从新打开的窗口启动平台。

## 提交一次优化

1. 打开 `启动医疗平台.cmd`，进入一个可写医疗案例，在“功能分析”中选择当前模型已完成的蒙特卡洛运行作为基准。
2. 进入“韧性提升”，选择灾前加固、灾中应急或灾后恢复。首次试用可选“灾后恢复”，该阶段直接使用基准运行中的医院能力和结构修复工期。
3. 在“求解算法设置”中将“求解算法”选为 **Gurobi**，按需设置搜索时间上限和目标最优性差距，然后点击“缩减场景并生成方案”。
4. 在结果区或导出的方案报告中核对实际算法 **Gurobi**、终止原因和最终最优性差距。若达到时间上限，按实际返回的可行解及差距解释结果。

检测命令只能确认程序路径；实际求解还会检验许可。若任务提示许可错误，先确认当前 Windows 账户可使用该许可，再重提任务。若暂时无法使用许可，可在页面手动改选 **GA 遗传算法**，三个提升阶段均支持 GA。
