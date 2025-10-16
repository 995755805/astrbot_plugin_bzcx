"""
本子图片搜索插件

通过图片搜索漫画出处,支持多个搜索引擎:
- SauceNAO: 最常用的二次元图片搜索
- ascii2d: 日本的以图搜图服务  
- EHentai: 专门的本子搜索

使用方法:
/本子搜图 [图片] - 搜索图片出处
/本子搜图帮助 - 显示帮助信息
"""

import io
import asyncio
import re
from typing import List, Dict, Any, Optional
from pathlib import Path

import httpx
from PIL import Image as PILImage

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.star import Context, Star, register
from astrbot.api import logger, AstrBotConfig


class SearchEngine:
    """搜索引擎基类"""
    
    def __init__(self, client: httpx.AsyncClient, min_similarity: int = 60):
        self.client = client
        self.min_similarity = min_similarity
    
    async def search(self, image_data: bytes) -> Dict[str, Any]:
        """执行搜索,返回标准格式的结果"""
        raise NotImplementedError


class SauceNAOEngine(SearchEngine):
    """SauceNAO搜索引擎"""
    
    def __init__(self, client: httpx.AsyncClient, api_key: str = "", 
                 max_results: int = 3, min_similarity: int = 60):
        super().__init__(client, min_similarity)
        self.api_key = api_key
        self.max_results = max_results
        self.base_url = "https://saucenao.com/search.php"
    
    async def search(self, image_data: bytes) -> Dict[str, Any]:
        """搜索图片"""
        try:
            params = {
                "output_type": 2,  # JSON输出
                "numres": self.max_results,
                "db": 999,  # 搜索所有数据库
            }
            if self.api_key:
                params["api_key"] = self.api_key
            
            files = {"file": ("image.jpg", image_data, "image/jpeg")}
            
            response = await self.client.post(
                self.base_url,
                params=params,
                files=files,
                timeout=45
            )
            
            if response.status_code != 200:
                return {
                    "success": False,
                    "engine": "SauceNAO",
                    "error": f"HTTP {response.status_code}"
                }
            
            data = response.json()
            results = []
            
            if "results" in data:
                for item in data["results"][:self.max_results]:
                    similarity = float(item["header"]["similarity"])
                    if similarity < self.min_similarity:
                        continue
                    
                    result_data = item.get("data", {})
                    title = result_data.get("title", "未知标题")
                    
                    # 提取URL
                    urls = []
                    if "ext_urls" in result_data:
                        urls = result_data["ext_urls"][:2]  # 最多2个链接
                    
                    # 提取作者信息
                    author = result_data.get("author", result_data.get("member_name", "未知作者"))
                    
                    # 提取来源
                    source = result_data.get("source", "")
                    
                    results.append({
                        "title": title,
                        "similarity": similarity,
                        "author": author,
                        "source": source,
                        "urls": urls,
                        "thumbnail": item["header"].get("thumbnail", "")
                    })
            
            return {
                "success": True,
                "engine": "SauceNAO",
                "results": results,
                "message": f"找到 {len(results)} 个结果"
            }
            
        except Exception as e:
            logger.error(f"SauceNAO搜索失败: {e}", exc_info=True)
            return {
                "success": False,
                "engine": "SauceNAO",
                "error": str(e)
            }


class Ascii2dEngine(SearchEngine):
    """ascii2d搜索引擎"""
    
    def __init__(self, client: httpx.AsyncClient, max_results: int = 3, 
                 min_similarity: int = 60):
        super().__init__(client, min_similarity)
        self.max_results = max_results
        self.base_url = "https://ascii2d.net/search/uri"
    
    async def search(self, image_data: bytes) -> Dict[str, Any]:
        """搜索图片"""
        try:
            from bs4 import BeautifulSoup
            
            # 第一步: 上传图片
            files = {"file": ("image.jpg", image_data, "image/jpeg")}
            response = await self.client.post(
                "https://ascii2d.net/search/file",
                files=files,
                timeout=45
            )
            
            if response.status_code != 200:
                return {
                    "success": False,
                    "engine": "ascii2d",
                    "error": f"HTTP {response.status_code}"
                }
            
            # 第二步: 解析结果页面
            soup = BeautifulSoup(response.text, "lxml")
            results = []
            
            items = soup.select(".item-box")[:self.max_results]
            for item in items:
                try:
                    # 提取缩略图
                    img_tag = item.select_one(".image-box img")
                    thumbnail = img_tag["src"] if img_tag and "src" in img_tag.attrs else ""
                    if thumbnail.startswith("//"):
                        thumbnail = "https:" + thumbnail
                    
                    # 提取详情框
                    detail = item.select_one(".detail-box")
                    if not detail:
                        continue
                    
                    # 提取标题和链接
                    title_tag = detail.select_one("h6 a")
                    title = title_tag.text.strip() if title_tag else "未知标题"
                    url = title_tag["href"] if title_tag and "href" in title_tag.attrs else ""
                    if url.startswith("//"):
                        url = "https:" + url
                    
                    # 提取作者
                    author_tag = detail.select_one("small a")
                    author = author_tag.text.strip() if author_tag else "未知作者"
                    
                    results.append({
                        "title": title,
                        "similarity": None,  # ascii2d不提供相似度
                        "author": author,
                        "source": "",
                        "urls": [url] if url else [],
                        "thumbnail": thumbnail
                    })
                except Exception as e:
                    logger.warning(f"解析ascii2d结果项失败: {e}")
                    continue
            
            return {
                "success": True,
                "engine": "ascii2d",
                "results": results,
                "message": f"找到 {len(results)} 个结果"
            }
            
        except Exception as e:
            logger.error(f"ascii2d搜索失败: {e}", exc_info=True)
            return {
                "success": False,
                "engine": "ascii2d",
                "error": str(e)
            }


class EHentaiEngine(SearchEngine):
    """EHentai搜索引擎"""
    
    def __init__(self, client: httpx.AsyncClient, cookies: str = "",
                 max_results: int = 3, min_similarity: int = 60):
        super().__init__(client, min_similarity)
        self.cookies = self._parse_cookies(cookies)
        self.max_results = max_results
        self.base_url = "https://upld.e-hentai.org/image_lookup.php"
    
    def _parse_cookies(self, cookie_str: str) -> Dict[str, str]:
        """解析cookie字符串"""
        if not cookie_str:
            return {}
        cookies = {}
        for item in cookie_str.split(";"):
            item = item.strip()
            if "=" in item:
                key, value = item.split("=", 1)
                cookies[key.strip()] = value.strip()
        return cookies
    
    async def search(self, image_data: bytes) -> Dict[str, Any]:
        """搜索图片"""
        try:
            from bs4 import BeautifulSoup
            
            # 上传图片进行搜索
            files = {"sfile": ("image.jpg", image_data, "image/jpeg")}
            data = {
                "f_sfile": "File Search",
                "fs_similar": "on",
                "fs_covers": "on"
            }
            
            response = await self.client.post(
                self.base_url,
                files=files,
                data=data,
                cookies=self.cookies,
                timeout=45,
                follow_redirects=True
            )
            
            if response.status_code != 200:
                return {
                    "success": False,
                    "engine": "EHentai",
                    "error": f"HTTP {response.status_code}"
                }
            
            # 解析结果
            soup = BeautifulSoup(response.text, "lxml")
            results = []
            
            # 查找画廊项目
            gallery_items = soup.select(".gtr0, .gtr1")[:self.max_results]
            for item in gallery_items:
                try:
                    # 提取标题和链接
                    title_tag = item.select_one(".glink")
                    if not title_tag:
                        continue
                    
                    title = title_tag.text.strip()
                    url = title_tag["href"] if "href" in title_tag.attrs else ""
                    
                    # 提取缩略图
                    img_tag = item.select_one(".glthumb img")
                    thumbnail = img_tag["src"] if img_tag and "src" in img_tag.attrs else ""
                    
                    # 提取其他信息
                    category = item.select_one(".cn")
                    category_text = category.text.strip() if category else ""
                    
                    results.append({
                        "title": title,
                        "similarity": None,  # EHentai不提供相似度
                        "author": "",
                        "source": category_text,
                        "urls": [url] if url else [],
                        "thumbnail": thumbnail
                    })
                except Exception as e:
                    logger.warning(f"解析EHentai结果项失败: {e}")
                    continue
            
            return {
                "success": True,
                "engine": "EHentai",
                "results": results,
                "message": f"找到 {len(results)} 个结果"
            }
            
        except Exception as e:
            logger.error(f"EHentai搜索失败: {e}", exc_info=True)
            return {
                "success": False,
                "engine": "EHentai",
                "error": str(e)
            }


class IqdbEngine(SearchEngine):
    """IQDB搜索引擎 - 二次元图片数据库"""
    
    def __init__(self, client: httpx.AsyncClient, max_results: int = 3, 
                 min_similarity: int = 60):
        super().__init__(client, min_similarity)
        self.max_results = max_results
        self.base_url = "https://iqdb.org/"
    
    async def search(self, image_data: bytes) -> Dict[str, Any]:
        """搜索图片"""
        try:
            from bs4 import BeautifulSoup
            
            # 上传图片进行搜索
            files = {"file": ("image.jpg", image_data, "image/jpeg")}
            data = {"MAX_FILE_SIZE": "8388608"}  # 8MB
            
            response = await self.client.post(
                self.base_url,
                files=files,
                data=data,
                timeout=45,
                follow_redirects=True
            )
            
            if response.status_code != 200:
                return {
                    "success": False,
                    "engine": "IQDB",
                    "error": f"HTTP {response.status_code}"
                }
            
            # 解析结果
            soup = BeautifulSoup(response.text, "lxml")
            results = []
            
            # 查找搜索结果
            result_tables = soup.select("table")
            for table in result_tables[:self.max_results + 1]:  # 第一个是查询图片
                try:
                    # 跳过"Your image"表格
                    if "Your image" in table.text:
                        continue
                    
                    # 提取相似度
                    similarity_text = table.text
                    similarity = None
                    if "% similarity" in similarity_text:
                        import re
                        match = re.search(r'(\d+)%\s+similarity', similarity_text)
                        if match:
                            similarity = float(match.group(1))
                            if similarity < self.min_similarity:
                                continue
                    
                    # 提取链接和标题
                    links = table.select("a")
                    if not links:
                        continue
                    
                    main_link = None
                    title = "未知标题"
                    for link in links:
                        href = link.get("href", "")
                        if href and not href.startswith("//"):
                            main_link = href
                            title = link.text.strip() or "未知标题"
                            break
                    
                    if not main_link:
                        continue
                    
                    # 提取缩略图
                    img_tag = table.select_one("img")
                    thumbnail = ""
                    if img_tag and "src" in img_tag.attrs:
                        thumbnail = img_tag["src"]
                        if thumbnail.startswith("//"):
                            thumbnail = "https:" + thumbnail
                        elif not thumbnail.startswith("http"):
                            thumbnail = self.base_url.rstrip("/") + "/" + thumbnail.lstrip("/")
                    
                    results.append({
                        "title": title,
                        "similarity": similarity,
                        "author": "",
                        "source": "IQDB",
                        "urls": [main_link],
                        "thumbnail": thumbnail
                    })
                    
                    if len(results) >= self.max_results:
                        break
                        
                except Exception as e:
                    logger.warning(f"解析IQDB结果项失败: {e}")
                    continue
            
            return {
                "success": True,
                "engine": "IQDB",
                "results": results,
                "message": f"找到 {len(results)} 个结果"
            }
            
        except Exception as e:
            logger.error(f"IQDB搜索失败: {e}", exc_info=True)
            return {
                "success": False,
                "engine": "IQDB",
                "error": str(e)
            }


@register(
    "astrbot_plugin_bzcx",
    "giri",
    "本子图片搜索插件,通过图片查找漫画出处。集成IQDB等4个搜索引擎,获取soutubot.moe同款结果",
    "1.0.1",
    ""
)
class BenziSearchPlugin(Star):
    """本子图片搜索插件主类"""
    
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        
        # 读取配置
        self.saucenao_api_key = config.get("saucenao_api_key", "").strip()
        self.ehentai_cookies = config.get("ehentai_cookies", "").strip()
        self.proxy = config.get("proxy", "").strip()
        self.max_results = max(1, min(5, config.get("max_results", 3)))
        self.timeout = config.get("timeout", 45)
        self.min_similarity = max(1, min(100, config.get("min_similarity", 60)))
        
        # 启用的搜索引擎
        self.enable_ascii2d = config.get("enable_ascii2d", True)
        self.enable_saucenao = config.get("enable_saucenao", True)
        self.enable_ehentai = config.get("enable_ehentai", True)
        self.enable_iqdb = config.get("enable_iqdb", True)
        
        # HTTP客户端
        self.client: Optional[httpx.AsyncClient] = None
        
        logger.info(f"本子搜图插件已加载")
        logger.info(f"启用的引擎: SauceNAO={self.enable_saucenao}, "
                   f"ascii2d={self.enable_ascii2d}, EHentai={self.enable_ehentai}, "
                   f"IQDB={self.enable_iqdb}")
    
    async def _ensure_client(self):
        """确保HTTP客户端已初始化"""
        if self.client is None or self.client.is_closed:
            # httpx 使用 proxy 参数（单数），不是 proxies
            proxy = self.proxy if self.proxy else None
            self.client = httpx.AsyncClient(
                proxy=proxy,  # 修正：使用 proxy 而不是 proxies
                timeout=self.timeout,
                follow_redirects=True,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 (KHTML, like Gecko) "
                                "Chrome/120.0.0.0 Safari/537.36"
                }
            )
    
    async def terminate(self):
        """插件卸载时的清理"""
        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("本子搜图插件已卸载")
    
    def _extract_image_from_message(self, event: AstrMessageEvent) -> Optional[Image]:
        """从消息中提取图片组件"""
        message_chain = event.get_messages()
        logger.debug(f"消息链内容: {message_chain}")
        
        for comp in message_chain:
            logger.debug(f"消息组件类型: {type(comp)}, 内容: {comp}")
            if isinstance(comp, Image):
                logger.info(f"找到图片组件: {comp}")
                return comp
        
        logger.warning("未在消息中找到图片组件")
        return None
    
    async def _download_image(self, image_comp: Image) -> Optional[bytes]:
        """下载图片数据"""
        try:
            await self._ensure_client()
            
            # 尝试多种方式获取图片 URL
            image_url = None
            
            # 方式1: 直接获取 url 属性
            if hasattr(image_comp, 'url') and image_comp.url:
                image_url = image_comp.url
                logger.info(f"通过 url 属性获取图片: {image_url}")
            
            # 方式2: 获取 file 属性
            elif hasattr(image_comp, 'file') and image_comp.file:
                image_url = image_comp.file
                logger.info(f"通过 file 属性获取图片: {image_url}")
            
            # 方式3: 检查 __dict__
            elif hasattr(image_comp, '__dict__'):
                logger.debug(f"图片组件属性: {image_comp.__dict__}")
                # 尝试从属性中找到 URL
                for attr_name in ['url', 'file', 'path', 'src']:
                    if hasattr(image_comp, attr_name):
                        attr_value = getattr(image_comp, attr_name)
                        if attr_value and isinstance(attr_value, str):
                            image_url = attr_value
                            logger.info(f"通过 {attr_name} 属性获取图片: {image_url}")
                            break
            
            if not image_url:
                logger.error(f"无法获取图片URL，图片组件信息: type={type(image_comp)}, attrs={dir(image_comp)}")
                return None
            
            logger.info(f"开始下载图片: {image_url}")
            
            # 下载图片
            response = await self.client.get(image_url, timeout=30)
            
            if response.status_code == 200:
                image_data = response.content
                logger.info(f"图片下载成功，大小: {len(image_data)} bytes")
                
                # 检查文件大小(最大25MB)
                if len(image_data) > 25 * 1024 * 1024:
                    logger.warning("图片文件过大,超过25MB")
                    return None
                
                return image_data
            else:
                logger.warning(f"下载图片失败: HTTP {response.status_code}, URL: {image_url}")
                return None
                
        except Exception as e:
            logger.error(f"下载图片时出错: {e}", exc_info=True)
            logger.error(f"图片组件详细信息: {image_comp}")
            return None
    
    async def _search_all_engines(self, image_data: bytes) -> List[Dict[str, Any]]:
        """使用所有启用的引擎进行搜索"""
        await self._ensure_client()
        
        tasks = []
        
        if self.enable_saucenao:
            engine = SauceNAOEngine(
                self.client, 
                self.saucenao_api_key,
                self.max_results,
                self.min_similarity
            )
            tasks.append(engine.search(image_data))
        
        if self.enable_ascii2d:
            engine = Ascii2dEngine(
                self.client,
                self.max_results,
                self.min_similarity
            )
            tasks.append(engine.search(image_data))
        
        if self.enable_ehentai:
            engine = EHentaiEngine(
                self.client,
                self.ehentai_cookies,
                self.max_results,
                self.min_similarity
            )
            tasks.append(engine.search(image_data))
        
        if self.enable_iqdb:
            engine = IqdbEngine(
                self.client,
                self.max_results,
                self.min_similarity
            )
            tasks.append(engine.search(image_data))
        
        # 并发执行所有搜索
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        # 过滤掉异常结果
        valid_results = []
        for result in results:
            if isinstance(result, dict):
                valid_results.append(result)
            elif isinstance(result, Exception):
                logger.error(f"搜索引擎异常: {result}", exc_info=result)
        
        return valid_results
    
    def _format_results(self, all_results: List[Dict[str, Any]]) -> str:
        """格式化搜索结果为文本"""
        output_lines = ["🔍 本子图片搜索结果\n"]
        
        total_results = 0
        for engine_result in all_results:
            engine_name = engine_result.get("engine", "未知引擎")
            
            if not engine_result.get("success"):
                error = engine_result.get("error", "未知错误")
                output_lines.append(f"❌ {engine_name}: 搜索失败 - {error}\n")
                continue
            
            results = engine_result.get("results", [])
            if not results:
                output_lines.append(f"⚠️ {engine_name}: 未找到结果\n")
                continue
            
            output_lines.append(f"\n{'='*30}")
            output_lines.append(f"📚 {engine_name} ({len(results)}个结果)")
            output_lines.append(f"{'='*30}\n")
            
            for i, item in enumerate(results, 1):
                title = item.get("title", "未知标题")
                similarity = item.get("similarity")
                author = item.get("author", "")
                urls = item.get("urls", [])
                
                output_lines.append(f"#{i} {title}")
                
                if similarity is not None:
                    output_lines.append(f"   相似度: {similarity:.1f}%")
                
                if author:
                    output_lines.append(f"   作者: {author}")
                
                if urls:
                    for url in urls[:2]:  # 最多显示2个链接
                        output_lines.append(f"   🔗 {url}")
                
                output_lines.append("")  # 空行分隔
            
            total_results += len(results)
        
        if total_results == 0:
            output_lines.append("\n💡 提示: 所有引擎都未找到结果,可能是:")
            output_lines.append("   1. 图片质量不佳或分辨率太低")
            output_lines.append("   2. 图片来源较冷门")
            output_lines.append("   3. 网络连接问题")
        else:
            output_lines.append(f"\n✅ 总共找到 {total_results} 个结果")
        
        return "\n".join(output_lines)
    
    @filter.command("本子搜图帮助")
    async def show_help(self, event: AstrMessageEvent):
        """显示帮助信息"""
        help_text = """📖 本子图片搜索插件使用帮助

🎯 功能说明:
通过图片搜索漫画本子的出处信息

🔍 支持的搜索引擎:
• SauceNAO - 最常用的二次元图片搜索
• ascii2d - 日本的以图搜图服务
• EHentai - 专门的本子画廊搜索
• IQDB - 二次元图片数据库(soutubot.moe核心引擎)

📝 使用方法:
/本子搜图 [附带图片] - 搜索图片出处
/本子搜图帮助 - 显示本帮助信息

💡 使用提示:
1. 建议使用清晰、完整的图片
2. 支持jpg、png、gif、webp等格式
3. 图片大小限制25MB以内
4. 相似度越高结果越准确

⚙️ 配置说明:
• SauceNAO API密钥: 提高搜索配额
• EHentai Cookies: 获取更完整的结果
• 代理设置: 访问某些被墙的网站

❓ 常见问题:
Q: 为什么搜不到结果?
A: 可能是图片来源较冷门,或网络问题

Q: 如何提高搜索成功率?
A: 使用高清原图,配置API密钥和Cookies

Q: 支持哪些图片?
A: 主要是二次元/本子类图片,真人照片效果不佳"""
        
        yield event.plain_result(help_text)
        event.stop_event()
    
    @filter.command("本子搜图")
    async def search_image(self, event: AstrMessageEvent):
        """搜索本子图片出处 - 发送图片来查找出处"""
        try:
            # 提取图片
            image_comp = self._extract_image_from_message(event)
            if not image_comp:
                yield event.plain_result(
                    "❌ 请在指令后附带图片\n\n"
                    "使用方法: /本子搜图 [图片]\n"
                    "需要帮助请发送: /本子搜图帮助"
                )
                event.stop_event()
                return
            
            # 提示开始搜索
            yield event.plain_result("🔍 正在搜索中,请稍候...\n(同时使用多个引擎搜索可能需要10-30秒)")
            
            # 下载图片
            image_data = await self._download_image(image_comp)
            if not image_data:
                error_msg = "❌ 下载图片失败\n\n"
                error_msg += "可能的原因:\n"
                error_msg += "1. 图片链接已失效\n"
                error_msg += "2. 网络连接问题\n"
                error_msg += "3. 图片格式不支持\n\n"
                error_msg += "建议:\n"
                error_msg += "- 重新发送图片\n"
                error_msg += "- 检查网络连接\n"
                error_msg += "- 查看日志获取详细错误信息"
                yield event.plain_result(error_msg)
                event.stop_event()
                return
            
            # 搜索
            all_results = await self._search_all_engines(image_data)
            
            # 格式化并发送结果
            result_text = self._format_results(all_results)
            yield event.plain_result(result_text)
            
        except Exception as e:
            logger.error(f"搜索过程出错: {e}", exc_info=True)
            yield event.plain_result(f"❌ 搜索时发生错误: {str(e)}\n\n请查看日志获取详细信息")
        finally:
            event.stop_event()

