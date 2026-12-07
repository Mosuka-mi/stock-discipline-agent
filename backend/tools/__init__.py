import pkgutil

SCHEMAS = []        # 每个工具给模型看的说明书
FUNCTIONS = {}      # "get_quote" -> 真实的函数
def register_tool(tool_schema: dict):
    def decorator(func):
        SCHEMAS.append(tool_schema)
        FUNCTIONS[tool_schema["function"]["name"]] = func
        return func
    return decorator

# 自动扫描本包内所有 .py 模块并导入，触发各自文件里的 @register_tool 注册
# 新增工具：往目录里放一个文件即可，无需在此手动 import
for _mod in pkgutil.iter_modules(__path__):
    __import__(f"{__name__}.{_mod.name}")
