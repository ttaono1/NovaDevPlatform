import ast
import importlib.util
import subprocess
import sys
import threading
from typing import Set, List

# 模块名与 pip 包名不一致时的映射表
# 例如：import Crypto -> pip install pycryptodome
MODULE_TO_PACKAGE_MAP = {
    "Crypto": "pycryptodome",
    "cv2": "opencv-python",
    "PIL": "Pillow",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "yaml": "PyYAML",
    "dotenv": "python-dotenv",
    "jwt": "PyJWT",
    "dateutil": "python-dateutil",
    "magic": "python-magic",
}

# 用于防止同一个包在同一个进程生命周期内重复尝试安装的缓存
_INSTALLED_CACHE: Set[str] = set()
_CACHE_LOCK = threading.Lock()

def get_imported_modules(script_code: str) -> Set[str]:
    """
    使用 AST 解析脚本中的 import 语句，提取顶级模块名
    """
    if not script_code:
        return set()
    
    try:
        tree = ast.parse(script_code)
    except SyntaxError:
        return set()
    
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name.split('.')[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                modules.add(node.module.split('.')[0])
    
    return modules

def is_module_installed(module_name: str) -> bool:
    """
    检查模块是否已安装
    """
    try:
        # 尝试查找模块的 spec
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False

def install_package(package_name: str):
    """
    执行 pip install 安装包
    """
    print(f"[*] Attempting to install missing dependency: {package_name}")
    try:
        # 使用 -m pip 确保安装到正确的 python 环境
        subprocess.check_call([sys.executable, "-m", "pip", "install", package_name])
        print(f"[+] Successfully installed {package_name}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"[!] Failed to install {package_name}: {e}")
        return False

def install_script_dependencies(script_code: str):
    """
    解析脚本依赖并自动安装缺失的包
    """
    if not script_code:
        return

    modules = get_imported_modules(script_code)
    
    # 过滤掉内置模块和已安装模块
    # 注意：这里可能无法完美识别所有内置模块，但 pip install 内置模块通常会报错或提示已满足
    missing_packages = []
    
    with _CACHE_LOCK:
        for mod in modules:
            if mod in _INSTALLED_CACHE:
                continue
            
            # 如果模块在当前环境找不到，且不在缓存中，则尝试安装
            if not is_module_installed(mod):
                missing_packages.append(mod)

    if not missing_packages:
        return

    # 执行安装：使用映射表将模块名转换为正确的 pip 包名
    for mod_name in missing_packages:
        pip_pkg = MODULE_TO_PACKAGE_MAP.get(mod_name, mod_name)
        success = install_package(pip_pkg)
        if success:
            with _CACHE_LOCK:
                _INSTALLED_CACHE.add(mod_name)
