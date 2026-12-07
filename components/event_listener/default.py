from __future__ import annotations

import logging
import re

import aiohttp
from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import context, events
from langbot_plugin.api.entities.builtin.platform import message

from core.datacard_search import search_data_cards
from utils.forward_message import ForwardMessageSender

logger = logging.getLogger(__name__)
COMMAND = re.compile(r"[/／]?流量卡\s*(.*)", re.DOTALL)
RESULT_LIMIT = 3


class DefaultEventListener(EventListener):
    async def initialize(self):
        await super().initialize()
        config = self.plugin.get_config()
        self.llkshop_id = config.get("llkshop_id") or "3abcd2e80b9b4694"
        self.use_forward = config.get("use_forward", False)
        self.forward_threshold = config.get("forward_threshold", 1)
        self.forward_sender = ForwardMessageSender(
            http_url=config.get("onebot_api_url") or "http://127.0.0.1:3000",
            access_token=config.get("onebot_access_token"),
        )

        @self.handler(events.PersonMessageReceived)
        @self.handler(events.GroupMessageReceived)
        async def handler(event_context: context.EventContext):
            event = event_context.event
            text = "".join(part.text for part in event.message_chain if isinstance(part, message.Plain)).strip()
            match = COMMAND.fullmatch(text)
            if not match:
                return

            event_context.prevent_default()
            keyword = match.group(1).strip()
            if not keyword:
                await event_context.reply(message.MessageChain([
                    message.Plain(text="发送「流量卡 9元」或「流量卡 广东」查询。"),
                ]))
                return

            try:
                result = await search_data_cards(keyword, self.llkshop_id)
            except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
                logger.warning("Data card shop query failed", exc_info=True)
                await event_context.reply(message.MessageChain([
                    message.Plain(text="流量卡查询服务暂时不可用，请稍后重试。"),
                ]))
                return

            sections = self._result_sections(keyword, result)
            group_id = str(event.launcher_id)
            if (
                self.use_forward
                and isinstance(event, events.GroupMessageReceived)
                and group_id.isascii()
                and group_id.isdecimal()
                and len(result["results"]) > self.forward_threshold
            ):
                try:
                    forwarded = await self.forward_sender.send_forward(
                        group_id=int(group_id),
                        messages=[
                            {"content": [{"type": "text", "data": {"text": section}}]}
                            for section in sections
                        ],
                        prompt=f"流量卡查询 - {keyword}",
                        summary=f"找到 {result['total_count']} 个产品",
                        nickname="流量卡助手",
                    )
                    if forwarded.get("success"):
                        return
                    logger.info("OneBot forwarding failed, falling back to a normal reply")
                except Exception:
                    logger.warning("OneBot forwarding failed", exc_info=True)

            await event_context.reply(message.MessageChain([
                message.Plain(text="\n\n".join(sections)),
            ]))

    @staticmethod
    def _result_sections(keyword, result):
        shop = f"店铺：{result['shop_link']}"
        if not result["success"]:
            return [f"没有找到「{keyword}」的流量卡。", shop]

        products = result["results"][:RESULT_LIMIT]
        total = result["total_count"]
        heading = f"「{keyword}」找到 {total} 款流量卡"
        if total > len(products):
            heading += f"，显示前 {len(products)} 款"
        sections = [heading]
        for index, product in enumerate(products, start=1):
            metrics = [
                f"{label} {product[field]}"
                for field, label in (("通用流量", "通用"), ("定向流量", "定向"), ("通话时长", "通话"))
                if product[field]
            ]
            if product["适用年龄"]:
                metrics.append(product["适用年龄"])
            lines = [f"{index}. {product['产品名称']}"]
            if metrics:
                lines.append(" · ".join(metrics))
            lines.append(f"详情：{product['详情链接']}")
            sections.append("\n".join(lines))
        return [*sections, shop]
