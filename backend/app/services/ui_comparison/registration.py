"""
P2-A: ECC 全局配准，求设计参考图与实际截图之间残余的子像素平移偏差，叠加在 P0-1 已经
修好的 x/y 独立 scale 之上。

P0-1 用截图宽度/高度分别除以设计稿宽高算出 scale/scale_y，解决的是"整体缩放比例不对"
（比如手动截图跟设计稿画板宽高比不一致）。但就算缩放比例完全对，两张图之间仍然可能有
一个固定的像素级平移——比如截图本身带了几像素的外边距、或者用户截图时没有严丝合缝对齐
画板边缘。ECC (Enhanced Correlation Coefficient) 是经典的图像配准算法，用来找这类残余
平移量。

必须做收敛质量校验：`cv2.findTransformECC` 对大片纯色、自相似的 UI 截图（按钮、卡片、
留白区域很多）不总能收敛到有意义的结果，参考实现里常见的坑是直接丢弃返回值里的相关系数
（`_, warp_matrix = cv2.findTransformECC(...)`），对失败/低置信度的配准毫无感知，
把噪音当成真实偏移用。这里显式接住相关系数，低于阈值或抛异常都返回 (0.0, 0.0)（不生效，
退化成 P0-1 的结果），不静默假装成功。
"""
import logging

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# 相关系数低于这个值就认为没收敛到有意义的结果，丢弃这次配准（不生效，返回零偏移）
_ECC_MIN_CORRELATION = 0.6

# ECC 迭代终止条件：最多迭代这么多次，或相关系数变化小于这个阈值就停
_ECC_MAX_ITERATIONS = 100
_ECC_EPSILON = 1e-4


def compute_ecc_offset(
    ref_img: np.ndarray,
    actual_img: np.ndarray,
    scale_x: float,
    scale_y: float,
    design_image_scale: float,
    min_correlation: float = _ECC_MIN_CORRELATION,
) -> tuple[float, float]:
    """
    返回 (dx, dy)：残余平移偏差，单位是"实际截图原生像素"（可以直接加到 engine.py 里的
    aox/aoy 上）。失败/低置信度一律返回 (0.0, 0.0)，不影响 P0-1 已经算好的独立 x/y
    scale 结果。

    ref_img 每设计单位的像素密度是 design_image_scale，actual_img 是 scale_x/scale_y，
    两者不一样，直接对两张原图跑 ECC 没有意义——先把 actual_img 按比例缩放，对齐到跟
    ref_img 相同的像素密度，再跑配准，最后把结果换算回 actual_img 的原生像素单位。
    """
    if scale_x <= 0 or scale_y <= 0 or design_image_scale <= 0:
        return 0.0, 0.0
    try:
        resize_fx = design_image_scale / scale_x
        resize_fy = design_image_scale / scale_y

        gray_ref = cv2.cvtColor(ref_img, cv2.COLOR_BGR2GRAY)
        gray_actual = cv2.cvtColor(actual_img, cv2.COLOR_BGR2GRAY)
        actual_resized = cv2.resize(
            gray_actual, None, fx=resize_fx, fy=resize_fy, interpolation=cv2.INTER_AREA,
        )

        # 两者对齐到同一像素密度后，尺寸未必完全一致（取整误差/内容范围不同），裁到
        # 重叠的最小区域，避免 findTransformECC 因为模板/输入图尺寸不一致直接报错
        # （这是参考实现里被忽略、最终静默吞掉的那个坑）。
        h = min(gray_ref.shape[0], actual_resized.shape[0])
        w = min(gray_ref.shape[1], actual_resized.shape[1])
        if h < 20 or w < 20:
            logger.info("ECC配准: 重叠区域过小(h=%d,w=%d)，跳过", h, w)
            return 0.0, 0.0
        template = gray_ref[:h, :w]
        moving = actual_resized[:h, :w]

        warp_matrix = np.eye(2, 3, dtype=np.float32)
        criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, _ECC_MAX_ITERATIONS, _ECC_EPSILON)
        cc, warp_matrix = cv2.findTransformECC(
            template, moving, warp_matrix, cv2.MOTION_TRANSLATION, criteria,
        )

        if cc < min_correlation:
            logger.info("ECC配准: 相关系数 %.3f 低于阈值 %.3f，判定未收敛，丢弃本次配准", cc, min_correlation)
            return 0.0, 0.0

        dx_ecc, dy_ecc = float(warp_matrix[0, 2]), float(warp_matrix[1, 2])
        # 换算回 actual_img 原生像素单位（resize_fx/fy 是"密度放大倍数"，配准结果要
        # 除回去才是 actual_img 自己坐标系下的偏移量）
        dx_actual = dx_ecc / resize_fx
        dy_actual = dy_ecc / resize_fy
        logger.info("ECC配准: 相关系数 %.3f，残余偏移 dx=%.2f dy=%.2f (actual像素)", cc, dx_actual, dy_actual)
        return dx_actual, dy_actual
    except cv2.error:
        logger.info("ECC配准: 未收敛(cv2.error)，丢弃本次配准", exc_info=True)
        return 0.0, 0.0
    except Exception:
        logger.exception("ECC配准: 计算失败，丢弃本次配准")
        return 0.0, 0.0
