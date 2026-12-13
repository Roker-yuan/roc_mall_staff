"""Select only a named navigation action from a redrawn, anonymous layout."""
import base64
from dataclasses import replace

from sqlmodel import select

from app.db.models import ModelConfig
from app.llm.client import LLMClient
from app.llm.model_config_resolver import resolve_model_config_for_runtime


def diagram(controls):
    # Render from scratch. No screenshot pixels, window title or arbitrary OCR.
    from AppKit import (NSBitmapImageRep, NSBitmapImageFileTypePNG, NSColor,
                        NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
                        NSGraphicsContext, NSRectFill, NSDeviceRGBColorSpace)
    from Foundation import NSString
    bitmap = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, 960, 600, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0
    )
    NSGraphicsContext.saveGraphicsState()
    try:
        NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap))
        NSColor.whiteColor().setFill()
        NSRectFill(((0, 0), (960, 600)))
        for item in controls:
            x, y = item["x"] * 875, (1-item["y"]) * 578
            NSString.stringWithString_(item["label"]).drawAtPoint_withAttributes_(
                (x, y), {NSFontAttributeName: NSFont.systemFontOfSize_(13),
                         NSForegroundColorAttributeName: NSColor.blackColor()})
    finally:
        NSGraphicsContext.restoreGraphicsState()
    png = bitmap.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
    return "data:image/png;base64," + base64.b64encode(bytes(png)).decode()


def navigator(db, tenant):
    def choose(layout, choices):
        config = db.exec(select(ModelConfig.id).where(
            ModelConfig.tenant_id == tenant, ModelConfig.enabled.is_(True),
            ModelConfig.is_default.is_(True))).first()
        if not config:
            return None
        model = resolve_model_config_for_runtime(db, tenant, config)
        client = LLMClient(replace(model, timeout_seconds=10, max_output_tokens=128))
        answer = client.generate_text(
            "你是界面导航助手。根据控件布局选择通往目标的一个候选入口。仅返回候选原文，不确定返回 NONE。",
            {"conversation_context": {"messages": [{
                "role": "user", "content": "当前窗口的匿名控件布局",
                "images": [{"type": "image_url", "image_url": {"url": diagram(layout)}}],
            }]}, "目标": "打开订单管理的付款日期筛选表单", "候选": list(choices)},
        ).strip()
        return answer if answer in choices else None
    return choose
