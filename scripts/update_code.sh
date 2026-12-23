#!/bin/bash
# ==============================================================================
# update_code.sh - 专属代码拉取与更新脚本（适用于 160 macOS 部署环境）
# 
# 用法:
#   ./update_code.sh           # 默认更新当前主工程 (NovaDev)
#   ./update_code.sh novadev   # 仅更新 NovaDev（兼容别名 testops）
#   ./update_code.sh testing   # 仅更新 ai-work-testing
#   ./update_code.sh work      # 仅更新 ai-work-testing 下的 aiworkmain (ai-work)
#   ./update_code.sh all       # 一键更新全部三个代码仓
# ==============================================================================

set -e

# 颜色输出
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

TARGET="${1:-novadev}"

# 基础目录定位
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NOVADEV_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
AI_WORK_TESTING_DIR="/Users/ugee/Documents/Project/GitProject/ai-work-testing/ai-work-testing"
AI_WORK_DIR="${AI_WORK_TESTING_DIR}/ai-work-main/ai-work"

pull_repo() {
    local name="$1"
    local dir="$2"
    local default_branch="$3"

    echo -e "${BLUE}====================================================${NC}"
    echo -e "${BLUE}  正在更新代码仓: ${YELLOW}${name}${NC}"
    echo -e "${BLUE}  路径: ${dir}${NC}"
    echo -e "${BLUE}====================================================${NC}"

    if [ ! -d "${dir}/.git" ]; then
        echo -e "${RED}[错误] 目录 ${dir} 不是有效的 Git 仓库，跳过。${NC}\n"
        return 1
    fi

    cd "${dir}"
    local current_branch
    current_branch=$(git rev-parse --abbrev-ref HEAD)
    echo -e "当前分支: ${YELLOW}${current_branch}${NC}"

    # 特殊处理：保存本地对环境配置文件的修改（如 160 上的特定 .env）与未跟踪文件
    local has_stash=0
    if [ -n "$(git status --porcelain)" ]; then
        echo -e "${YELLOW}检测到本地修改/未跟踪文件，临时保存至 stash...${NC}"
        git stash push -u -m "update_code_auto_stash_$(date +%Y%m%d%H%M%S)"
        has_stash=1
    fi

    echo -e "正在从远端拉取最新代码 (origin/${current_branch})..."
    git fetch origin "${current_branch}"
    git merge "origin/${current_branch}" || {
        echo -e "${RED}[警告] git merge 发生冲突，请手动检查处理。${NC}"
    }

    # 恢复 stash
    if [ "${has_stash}" -eq 1 ]; then
        echo -e "${YELLOW}正在恢复本地未提交修改 (git stash pop)...${NC}"
        git stash pop || true
    fi

    local latest_commit
    latest_commit=$(git log -1 --pretty=format:"%h - %an, %ar : %s")
    echo -e "${GREEN}✓ ${name} 更新完成！${NC}"
    echo -e "最新提交: ${YELLOW}${latest_commit}${NC}\n"
}

case "${TARGET}" in
    novadev|testops)
        pull_repo "NovaDev (主工程)" "${NOVADEV_DIR}" "tongtao"
        ;;
    testing)
        pull_repo "ai-work-testing" "${AI_WORK_TESTING_DIR}" "tongtao"
        ;;
    work)
        pull_repo "ai-work (aiworkmain)" "${AI_WORK_DIR}" "test-TT"
        ;;
    all)
        pull_repo "NovaDev (主工程)" "${NOVADEV_DIR}" "tongtao"
        pull_repo "ai-work-testing" "${AI_WORK_TESTING_DIR}" "tongtao"
        pull_repo "ai-work (aiworkmain)" "${AI_WORK_DIR}" "test-TT"
        ;;
    *)
        echo -e "${RED}未知目标: ${TARGET}${NC}"
        echo "支持的参数: novadev | testing | work | all"
        exit 1
        ;;
esac

echo -e "${GREEN}所有指定仓库代码更新流程执行完毕！${NC}"
