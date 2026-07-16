import xml.etree.ElementTree as ET
import json
import os
import uuid
from xml.dom import minidom
from typing import List

def generate_opml(cases: List[dict], title: str = "测试分析", filepath: str = None) -> str:
    """
    根据生成的测试用例生成 OPML 结构的格式（兼容 XMind 导入）
    返回 OPML 字符串，如果提供了 filepath 则一并保存到文件。
    
    用例映射结构推荐：
    - 文档题头 (Root)
      - 模块 A
        - 用例 1
          - 前置条件
          - 步骤
          - 预期
        - 用例 2
      - 模块 B
    """
    opml = ET.Element("opml", version="2.0")
    
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = title
    
    body = ET.SubElement(opml, "body")
    
    # 按照 hierarchy 结构聚合用例
    # root_data = { "sub_modules": {}, "cases": [] }
    root_data = {"sub_modules": {}, "cases": []}

    for case in cases:
        mod_path = case.get("module") or "默认模块"
        # 兼容多种分隔符，优先支持 >
        active_sep = ">"
        for sep in [">", " / ", " -> "]:
            if sep in mod_path:
                active_sep = sep
                break
        
        parts = [p.strip() for p in mod_path.split(active_sep)]
            
        # 递归找到或创建对应的模块节点
        current = root_data
        for part in parts:
            if part not in current["sub_modules"]:
                current["sub_modules"][part] = {"sub_modules": {}, "cases": []}
            current = current["sub_modules"][part]
        current["cases"].append(case)
        
    root_node = ET.SubElement(body, "outline", text=title)
    
    def build_outline(data_node, parent_element):
        # 先加子模块（按名称排序保证稳定性）
        for mod_name in sorted(data_node["sub_modules"].keys()):
            sub_data = data_node["sub_modules"][mod_name]
            mod_outline = ET.SubElement(parent_element, "outline", text=mod_name)
            build_outline(sub_data, mod_outline)
            
        # 再加当前层级的用例
        for case in data_node["cases"]:
            case_title = case.get("title") or "未命名用例"
            case_node = ET.SubElement(parent_element, "outline", text=case_title)
            
            # 优先级图标或文字
            pri = case.get("priority", "P1")
            ET.SubElement(case_node, "outline", text=f"优先级: {pri}")
            
            # 前置条件
            pre = case.get("precondition")
            if pre:
                ET.SubElement(case_node, "outline", text=f"前置条件: {pre}")
            
            # 测试步骤
            steps = case.get("steps")
            if steps:
                step_parent = ET.SubElement(case_node, "outline", text="测试步骤")
                if isinstance(steps, list):
                    for i, s in enumerate(steps, 1):
                        ET.SubElement(step_parent, "outline", text=f"{i}. {s}")
                else:
                    for line in str(steps).split("\n"):
                        if line.strip():
                            ET.SubElement(step_parent, "outline", text=line.strip())
                            
            # 预期结果
            exp = case.get("expected") or case.get("expected_result")
            if exp:
                exp_parent = ET.SubElement(case_node, "outline", text="预期结果")
                for line in str(exp).split("\n"):
                    if line.strip():
                        ET.SubElement(exp_parent, "outline", text=line.strip())

    build_outline(root_data, root_node)

    xmlstr = minidom.parseString(ET.tostring(opml, 'utf-8')).toprettyxml(indent="  ")
    
    if filepath:
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(xmlstr)
            
    return xmlstr
