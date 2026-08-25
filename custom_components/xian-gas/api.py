"""西安秦华天然气集成 - API 封装

参照 qinhua_gas 集成实现：
- 整个 payload JSON 序列化后作为 raw body 发送
- Content-Type: application/json
- 需要微信浏览器 User-Agent 等 Headers 伪装
"""

import json
import logging
import aiohttp

from .const import (
    API_METER_READ,
    API_FULSE_ANALYSIS,
    API_SEARCH_SELLGAS,
)

_LOGGER = logging.getLogger(__name__)

# 模拟微信浏览器的请求头（秦华 API 可能需要）
_DEFAULT_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36 "
        "NetType/WIFI MicroMessenger/7.0.20.1781(0x6700143B) "
        "WindowsWechat(0x63090b19) XWEB/14185 Flue"
    ),
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "http://wkf.qhgas.com",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class XianGasAPI:
    """秦华燃气 API 客户端"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        card_id: str,
        user_name: str,
        user_id: str,
        token_s_meter_read: str,
        token_s_fulse_benyue: str,
        token_s_fulse_shangyue: str,
        token_s_search_sellgas: str,
    ):
        self._session = session
        self._card_id = card_id
        self._user_name = user_name
        self._user_id = user_id
        self._token_s_meter_read = token_s_meter_read
        self._token_s_fulse_benyue = token_s_fulse_benyue
        self._token_s_fulse_shangyue = token_s_fulse_shangyue
        self._token_s_search_sellgas = token_s_search_sellgas

    async def _post(self, url: str, data_payload: dict, token: str) -> dict | None:
        """发送 POST 请求。

        整体结构: {"data": {...}, "tokenS": "..."}
        整个对象 JSON 序列化后作为 body 发送。
        """
        payload = {
            "data": data_payload,
            "tokenS": token,
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

        _LOGGER.debug("POST %s body: %s", url, body[:200])

        try:
            async with self._session.post(
                url,
                data=body,
                headers=_DEFAULT_HEADERS,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                text = await resp.text()
                _LOGGER.debug(
                    "Response [%s]: %s",
                    resp.status,
                    text[:300] if len(text) > 300 else text,
                )
                if resp.status == 200:
                    return json.loads(text)
                else:
                    _LOGGER.error(
                        "API error %s from %s: %s",
                        resp.status,
                        url.split("/")[-1],
                        text[:200],
                    )
                    return None
        except aiohttp.ClientError as e:
            _LOGGER.error("Request to %s failed: %s", url, e)
            return None
        except json.JSONDecodeError as e:
            _LOGGER.error("JSON decode failed for %s: %s", url, e)
            return None
        except Exception as e:
            _LOGGER.error("Unexpected error for %s: %s", url, e)
            return None

    async def fetch_meter_read(self) -> dict | None:
        """获取基础数据（余额、累计用气、单价、更新日期）"""
        data = {
            "cardId": self._card_id,
            "userName": self._user_name,
            "nowPrice": "2.18",  # 当前气价，API 需要但值不重要
        }
        return await self._post(API_METER_READ, data, self._token_s_meter_read)

    async def fetch_fulse_analysis(self, date_type: str) -> dict | None:
        """获取用气分析数据

        Args:
            date_type: "本月" 或 "上月"
        """
        token = (
            self._token_s_fulse_benyue
            if date_type == "本月"
            else self._token_s_fulse_shangyue
        )
        data = {
            "f_card_id": self._card_id,
            "dateType": date_type,
            "groupname": "day",
        }
        return await self._post(API_FULSE_ANALYSIS, data, token)

    async def fetch_search_sellgas(self) -> dict | None:
        """获取缴费记录"""
        data = {
            "userId": self._user_id,
            "cardId": self._card_id,
        }
        return await self._post(API_SEARCH_SELLGAS, data, self._token_s_search_sellgas)

    async def fetch_all(self) -> dict:
        """一次性获取所有数据

        Returns:
            dict with keys: ranqi, benyue, shangyue, jiaofei
        """
        ranqi = await self.fetch_meter_read()
        benyue = await self.fetch_fulse_analysis("本月")
        shangyue = await self.fetch_fulse_analysis("上月")
        jiaofei = await self.fetch_search_sellgas()

        return {
            "ranqi": ranqi,
            "benyue": benyue,
            "shangyue": shangyue,
            "jiaofei": jiaofei,
        }
