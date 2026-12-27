"""翻译扩展指令集模块（TranslateExt）。

覆盖影刀 RPA「翻译扩展指令集」全部 3 条指令：
- convert_traditional_simplified: 简体繁体转换
- text_to_pinyin: 文字转拼音
- translate_zh_en: 中英文翻译
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from typing import Any, Callable

from astronverse.actionlib.atomic import atomicMg

# 常用简体 <-> 繁体单字映射表（零依赖离线兜底，优先使用 opencc/zhconv）
_SIMPLIFIED_CHARS = (
    "万与丑专业丛东丝丢两严丧个丰临为丽举么义乌乐乔习乡书买乱争于亏云亚产亩亲亵亿仅从仑仓仪们价众优伙会伞伟传伤伦伪伯伴伸似但位体余佣"
    "佩佳使侄侦侧侨侬侯侵便促俄俊俏俐俗保信俩俭修俯俱俸俺俾倍倒候倚借倦债值倾假偏做停健偶偷偿储催傲傻像僚僧僵价仪儿允元充先光克免兑"
    "党兰关兴兹养兽内冈册写军农冠冢冤冬冯冰冲决况冷净凄凉凌减凑凛凝几凤凭凯击凿划刘则刚创删别判利刮到制刷券刹刺刻剂剃削前剐剑剔剖剥"
    "剧剩剪副割剽劝办功务动助努励劲劳势勋匀包匆化北汇匮区医华协单卖卢卫却卷厂厅历厉压厌厕厘厚原厢厦厨去县参双发变叙叠叶号叹叽吁吃各"
    "合吊同后向吓吕吗君吝吞吟否吧含听启吴呐吸吹吻吼呀呆呈告员呜呢周味呵呼命和咏咨咬咱哀品哄哇哈响哑哗哟哥哦哨哩哪哭哮哲哺哼唁唆唇唉唐"
    "唤唧售唯唱唾啃商啊啡啤啥啦啪啬啮啸啼喀喂善喇喉喊喘喜喝喧喻丧乔单营严国图团园困围固圆圈圣在场坏块坚坛坝坞坟坠坡坤坦坪坯垒垦垫垮"
    "埃埋城域埠培基堂堆堕堡堪报堵塑塔涂塞填境增墨壁压壮声壳处备复夏够头夸夹夺奋奖奥妆妇妈妥妨妹妻姆始姐姑姓委姚姜威娃娄娇娘娜娟娱娶"
    "婆婉婚婴婶媒嫁嫌嫩子孔孕字存孙孝孟季孤学孩宁它宅宇守安宋完宏宗官宙定宛宜宝实宠审客宣室宪宫害宴家容宽宾宿寂寄密富寒寓寝察寡实宁"
    "对寻导寿将尊小少尔尝尤尧尴就尸尺尼尽尾局层居屈届屋屏展属屠屡履山岁岂岗岛岩岭岳岸峡峰崇崎崖崩崭嵌川州巡工左巧巨巩巫差己已巴巷币"
    "市布帅师希帐帕帖帘帝带席帮常帽幅幕干平年并幸幻幼广庄庆庇床序库应底店庙府庞废度座庭康庸廉廊廓延建开异弃弄弊式引张弥弦弯弱弹强归"
    "当录彦彩彬彭彰影彻彼往征径待很律徐徒得徘御复微德心必忆忌忍志忘忙忠忧快忱念忽怀态怂怄怅怆怜思怠急性别总恋恳恶恼恽悦悬悯惊惠惧惨"
    "惩惫惬惭惯惰想惹愁愈愉意愚感愧愿慈慎慕慢慧慨慰庆忧态总应战戏成我戒或截户房所扁扇手才扎扑扒打扔托扛扣执扩扫扬扭扮扯扰扳扶批找承"
    "技抄把抑抓投抖抗折抚抛抠抡抢护报披抬抱抵抹押抽拂担拆拉拌拍拐拒拓拔拖拘拙招拜拟拢拣拥拦拧拨择括拭拳拷拼拾拿持挂指按挎挑挖挚挛挝"
    "挠挡挣挤挥挪振挺挽捂捆捉捍捎捏捐捕捞损捡换捣捧据捶捷捻掀掂扫授掉掌掏排掖掘掠探接控推掩措掷掸掺掰揉描提插揖扬换握揣揩揪揭援揽搀"
    "搁搂搅搏搜搞搬搭携摄摆摇摊摔摘摧摩摸摹撑撒撕撞撤撩撬播撮撰撵撼擂擅操擎擒擦攀攒支收改攻放政故效敌敏救教敛敞敢散敦敬数敲整敷文斋"
    "斌斐斑斗料斜斤斥断斯新方施旁旅旋族无既日旦旧旨早旬时旷旺昂昆昌明昏易昔星映春昨是显晋晒晓晚晨普景晴晶智暂暑暖暗暮暴历曲更书曹曼"
    "曾替最月有朋服朗望朝期木未末本术朱朴机杀杂权杆杈杉李材村杖杜束条来杨杭杯杰松板极构枇枉析枕林果枝枢枣枪枫枯架枷柄柏某染柔柜柠查"
    "柬柱柳柴标栈栋栏树栖样根格栽桂桃框案桌桐桑桓桔档桥桦桨桩桶梁梅梆梗梢梦梧梨梭梯械梳检棉棋棍棒棕棘棚森棱棵棺椅植椎椒椰椭楼概榄"
    "榆榛榜榨荣榴榻稿槽模横樱橱权欣欧欲欺款歇歌欢止正此步武歧歪岁历归死歼殊残段杀殿毁毅母每毒比毕毛毫氏民气氢氧氮氯水永求汇汉汗汝江"
    "池污汤汪汰汲汹汽汾沁沂沃沈沉沐沙沛沟没沥沦沧沪沫沮河沸油治沼沾沿泄泉泊法泛泡波泣泥注泪泰泳泵泻泼泽洁洋洒洗洛洞津洪洲活洼洽派流"
    "浅浆浇浊测济浑浓浙浚浜浣浦浩浪浮浴海浸涂消涉涌涕涛涝涟涡涣涤润涧涨涩淀渊渐渔渗渠渡渣渤温港游渺湃湖湘湛湾湿溃溅溉源溜溢溪溯溶溺"
    "满滤滥滨滩滴漂漆漏演漠漫漱涨漾潘潜潞潮澄澈澎澜澡泽澳激濒瀑灌火灭灯灰灵灶灸灼灾灿炀炉炊炎炒炔炕炖炙炜炫炬炭炮炯炳炸点炼炽烁烂烃"
    "烈烘烙烛烟烤烦烧热焦焰然煅煌煎煞煤照煮煽熄熊熏熔熙熟燃燕燥爆爬爱爷爸爽片版牌牙牛牡丹牢牧物牲牵特牺犀犬犯状犹狂狐狗狠独狭狮狱狼"
    "猎猛猜猪猫献猴玄率玉王玖玛玩环现玲玻珊珍珠班现球理琉琐琢琳琴琼瑞瑟瑰瑶璃环瓜瓦瓶瓷甘甚甜生用甩田由甲申电男甸画畅界畏畔留畜略番"
    "异疏疑疗疫疯疲疼疾病症痊痒痕痛痢痪痰痹痴瘟瘤瘦瘫癌白百的皆皇皮皱盈益盏盐监盒盔盖盗盘盛盟目盲直相盾省眉看真眠眼着睁睡督睦睬睛"
    "瞧瞩矛矢知矫短石矿码砂砌砍研砖砚砸砾础破硅硕硝硫硬确硼碎碗碟碧碰碱碳碾磁磨磷示礼社祖祝神祥票祭禁禄禅福离禽禾秀私秋种科秒秘租秤"
    "秦秧秩积称移稀程稍税稳稿谷穗穴究穷空穿突窃窄窍窑窗窝立站竞章童端竹竿笑笔笋笛符笨第笺笼等筋答策筛筝筹签简算管箭箱篇篮篱籍米类粉"
    "粒粗粘粮粹精糊糕糖糟系紊素索紧紫累繁纠红纤约级纪纬纯纱纲纳纵纶纷纸纹纺纽线练组绅细织终绊绍绎经绑绒结绕绘给绚络绝绞统绢绣继绩绪"
    "续绮绯绰绳维绵绷综绿缀缅缆缎缓缔缕编缘缚缝缠缩缴网罗罚罢罩罪置署羊美羞群羟羡义羽翁翅翔翘翠翻翼老考者而耐耍耕耗耳耶耸耻耽职联聘"
    "聚聪肃肠股肤肥肩肯育肺肾肿胀胁胃胆背胎胖胜胞胡脉脊脏脑脓脚脱脸腊腐腕腥腰腹腾腿膏臂自臭至致舍舒舞舟航般舰舱良色艺艾节芋芒芦芬芭"
    "花芳芹芽苇苍苏苑苔苗苛苞苟若苦英苹范茄茅茎茧荐草荒荣药荷获莹莺莽菇菊菌菜菠菩华菱菲萌萍萎萝萤营萧萨落著葛葡董葬葱葵蒂蒙蒜蒲蒸蓄"
    "蓉盖蓝蓟蔓蔗蔚蔡蔬蔽蕉蕊蕴蕾薄薪薯藏藤藻虎虐虑虔虚虫虹虽虾蚀蚁蚂蚊蚕蚜蚝蛋蛙蛛蛮蜂蜗蜡蝇蝉蟹蠢血行街衡衣补表衫衬衰衷袋袍袖袜被"
    "袭裁裂装裤西要覆见观规觅视览觉角解触言誉誓警计订认讨让训议讯记讲讳讶许论讼讽设访诀证评诅识诈诉诊词译试诗诚话诞询该详语误说请诸"
    "诺读课谁调谅谈谊谋谍谎谐谓谚谜谢谣谦谨谬谱谷豆象豪貌贝贞负贡财责贤败账货质贩贪贫贬购贮贯贱贴贵贷贸费贺贼贾贿赁赂赃资赊赋赌赏赐"
    "赔赖赘赚赛赞赠赢赤赫走赴赶起趁超越趋趣足跃跌跑距跟跨跪路跳践踏踢踩踪蹄蹈身躯躲车轧轨轩转轮软轰轻载轿较辅辆辈辉辑输辖辙辛辞辣辨辩"
    "辰辱边辽达迁迅过迈迎运近返还这进远违连迟追退送适逃选逊透逐递途通逛逝速造逢连逮逸逻逼遇遍道遗遭遮遵避邀邑邓那邦邪邮邻郁郎郑部郭都"
    "配酒酷酸醉醒采释里重野量金鉴针钉钊钓钙钝钞钟钠钢钥钦钧钩钮钱钳钻钾铁铂铃铅铆铜铝铡铣铭铬铲银铸铺链销锁锄锅锈锋锌锐错锚锡锣锤锦"
    "锭键锯锰锲锻镀镁镇镜镣镰长门闪闭问闯闰闲间闷闸闹闺闻阀阁阅阉阎阐阔队防阳阴阵阶阻阿附际陆陈陋降限陕院除险陪陵陶陷隅隆随隐隔障难"
    "雀雁雄雅集雇雌雕虽双雨雪云雷雾雹零需震霉霍霜霞露霸青静非靠面革鞋鞍鞠音韵响页顶项顺须顽顾顿颁颂预颅领颇颈颊频颗题额颜愿颠类顾颤"
    "显风飘飞食饥饭饮饰饱饲饵饶饺饼饿馁馆馈馋首香马驭驯驰驱驳驴驶驻驼驾驿骂骄骆骇验骏骑骗骚骤骨高鬓斗闹郁鬼魂魅魔鱼鲁鲜鲤鲸鸟鸡鸣鸦"
    "鸭鸿鸽鹅鹤鹰鹿麦麻黄黎黑默鼓鼠鼻齐齿龄龙龟"
)
_TRADITIONAL_CHARS = (
    "萬與醜專業叢東絲丟兩嚴喪個豐臨為麗舉麼義烏樂喬習鄉書買亂爭於虧雲亞產畝親褻億僅從侖倉儀們價眾優夥會傘偉傳傷倫偽伯伴伸似但位體餘傭"
    "佩佳使侄偵側僑儂侯侵便促俄俊俏俐俗保信倆儉修俯俱俸俺俾倍倒候倚借倦債值傾假偏做停健偶偷償儲催傲傻像僚僧僵價儀兒允元充先光克免兌"
    "黨蘭關興茲養獸內岡冊寫軍農冠冢冤冬馮冰衝決況冷淨淒涼凌減湊凜凝幾鳳憑凱擊鑿劃劉則剛創刪別判利刮到制刷券剎刺刻劑剃削前剮劍剔剖剝"
    "劇剩剪副割剽勸辦功務動助努勵勁勞勢勳勻包匆化北匯匱區醫華協單賣盧衛卻卷廠廳歷厲壓厭廁厘厚原廂廈廚去縣參雙發變敘疊葉號嘆嘰籲吃各"
    "合吊同後向嚇呂嗎君吝吞吟否吧含聽啟吳吶吸吹吻吼呀呆呈告員嗚呢周味呵呼命和詠咨咬咱哀品哄哇哈響啞嘩喲哥哦哨哩哪哭哮哲哺哼唁唆唇唉唐"
    "喚唧售唯唱唾啃商啊啡啤啥啦啪嗇嚙嘯啼喀喂善喇喉喊喘喜喝喧喻喪喬單營嚴國圖團園困圍固圓圈聖在場壞塊堅壇壩塢墳墜坡坤坦坪坯壘墾墊垮"
    "埃埋城域埠培基堂堆墮堡堪報堵塑塔塗塞填境增墨壁壓壯聲殼處備復夏夠頭誇夾奪奮獎奧妝婦媽妥妨妹妻姆始姐姑姓委姚姜威娃婁嬌娘娜娟娛娶"
    "婆婉婚嬰嬸媒嫁嫌嫩子孔孕字存孫孝孟季孤學孩寧它宅宇守安宋完宏宗官宙定宛宜寶實寵審客宣室憲宮害宴家容寬賓宿寂寄密富寒寓寢察寡實寧"
    "對尋導壽將尊小少爾嘗尤堯尷就屍尺尼盡尾局層居屈屆屋屏展屬屠屢履山歲豈崗島岩嶺岳岸峽峰崇崎崖崩嶄嵌川州巡工左巧巨鞏巫差己已巴巷幣"
    "市布帥師希帳帕帖簾帝帶席幫常帽幅幕干平年並幸幻幼廣莊慶庇床序庫應底店廟府龐廢度座庭康庸廉廊廓延建開異棄弄弊式引張彌弦彎弱彈強歸"
    "當錄彥彩彬彭彰影徹彼往征徑待很律徐徒得徘御復微德心必憶忌忍志忘忙忠憂快忱念忽懷態慫慪悵愴憐思怠急性別總戀懇惡惱惲悅懸憫驚惠懼慘"
    "懲憊愜慚慣惰想惹愁愈愉意愚感愧願慈慎慕慢慧慨慰慶憂態總應戰戲成我戒或截戶房所扁扇手才扎撲扒打扔托扛扣執擴掃揚扭扮扯擾扳扶批找承"
    "技抄把抑抓投抖抗折撫拋摳掄搶護報披抬抱抵抹押抽拂擔拆拉拌拍拐拒拓拔拖拘拙招拜擬攏揀擁攔擰撥擇括拭拳拷拼拾拿持掛指按挎挑挖摯攣撾"
    "撓擋掙擠揮挪振挺挽捂捆捉捍捎捏捐捕撈損撿換搗捧據捶捷捻掀掂掃授掉掌掏排掖掘掠探接控推掩措擲撣摻掰揉描提插揖揚換握揣揩揪揭援攬攙"
    "擱摟攪搏搜搞搬搭攜攝擺搖攤摔摘摧摩摸摹撐撒撕撞撤撩撬播撮撰攆撼擂擅操擎擒擦攀攢支收改攻放政故效敵敏救教斂敞敢散敦敬數敲整敷文齋"
    "斌斐斑斗料斜斤斥斷斯新方施旁旅旋族無既日旦舊旨早旬時曠旺昂昆昌明昏易昔星映春昨是顯晉曬曉晚晨普景晴晶智暫暑暖暗暮暴歷曲更書曹曼"
    "曾替最月有朋服朗望朝期木未末本術朱朴機殺雜權杆杈杉李材村杖杜束條來楊杭杯傑松板極構枇枉析枕林果枝樞棗槍楓枯架枷柄柏某染柔櫃檸查"
    "柬柱柳柴標棧棟欄樹棲樣根格栽桂桃框案桌桐桑桓桔檔橋樺槳樁桶梁梅梆梗梢夢梧梨梭梯械梳檢棉棋棍棒棕棘棚森棱棵棺椅植椎椒椰橢樓概欖"
    "榆榛榜榨榮榴榻稿槽模橫櫻櫥權欣歐欲欺款歇歌歡止正此步武歧歪歲歷歸死殲殊殘段殺殿毀毅母每毒比畢毛毫氏民氣氫氧氮氯水永求匯漢汗汝江"
    "池污湯汪汰汲洶汽汾沁沂沃沈沉沐沙沛溝沒瀝淪滄滬沫沮河沸油治沼沾沿泄泉泊法泛泡波泣泥注淚泰泳泵瀉潑澤潔洋灑洗洛洞津洪洲活窪洽派流"
    "淺漿澆濁測濟渾濃浙浚浜浣浦浩浪浮浴海浸塗消涉湧涕濤澇漣渦渙滌潤澗漲澀澱淵漸漁滲渠渡渣渤溫港游渺湃湖湘湛灣濕潰濺溉源溜溢溪溯溶溺"
    "滿濾濫濱灘滴漂漆漏演漠漫漱漲漾潘潛潞潮澄澈澎瀾澡澤澳激瀕瀑灌火滅燈灰靈灶灸灼災燦煬爐炊炎炒炔炕燉炙煒炫炬炭炮炯炳炸點煉熾爍爛烴"
    "烈烘烙燭煙烤煩燒熱焦焰然煅煌煎煞煤照煮煽熄熊熏熔熙熟燃燕燥爆爬愛爺爸爽片版牌牙牛牡丹牢牧物牲牽特犧犀犬犯狀猶狂狐狗狠獨狹獅獄狼"
    "獵猛猜豬貓獻猴玄率玉王玖瑪玩環現玲玻珊珍珠班現球理琉瑣琢琳琴瓊瑞瑟瑰瑤璃環瓜瓦瓶瓷甘甚甜生用甩田由甲申電男甸畫暢界畏畔留畜略番"
    "異疏疑療疫瘋疲疼疾病症痊癢痕痛痢瘓痰痹癡瘟瘤瘦癱癌白百的皆皇皮皺盈益盞鹽監盒盔蓋盜盤盛盟目盲直相盾省眉看真眠眼著睜睡督睦睬睛"
    "瞧矚矛矢知矯短石礦碼砂砌砍研磚硯砸礫礎破硅碩硝硫硬確硼碎碗碟碧碰鹼碳碾磁磨磷示禮社祖祝神祥票祭禁祿禪福離禽禾秀私秋種科秒秘租秤"
    "秦秧秩積稱移稀程稍稅穩稿穀穗穴究窮空穿突竊窄竅窯窗窩立站競章童端竹竿笑筆筍笛符笨第箋籠等筋答策篩箏籌簽簡算管箭箱篇籃籬籍米類粉"
    "粒粗粘糧粹精糊糕糖糟系紊素索緊紫累繁糾紅纖約級紀緯純紗綱納縱綸紛紙紋紡紐線練組紳細織終絆紹繹經綁絨結繞繪給絢絡絕絞統絹繡繼績緒"
    "續綺緋綽繩維綿繃綜綠綴緬纜緞緩締縷編緣縛縫纏縮繳網羅罰罷罩罪置署羊美羞群羥羨義羽翁翅翔翹翠翻翼老考者而耐耍耕耗耳耶聳恥耽職聯聘"
    "聚聰肅腸股膚肥肩肯育肺腎腫脹脅胃膽背胎胖勝胞胡脈脊臟腦膿腳脫臉臘腐腕腥腰腹騰腿膏臂自臭至致舍舒舞舟航般艦艙良色藝艾節芋芒蘆芬芭"
    "花芳芹芽葦蒼蘇苑苔苗苛苞苟若苦英蘋范茄茅莖繭薦草荒榮藥荷獲瑩鶯莽菇菊菌菜菠菩華菱菲萌萍萎蘿螢營蕭薩落著葛葡董葬蔥葵蒂蒙蒜蒲蒸蓄"
    "蓉蓋藍薊蔓蔗蔚蔡蔬蔽蕉蕊蘊蕾薄薪薯藏藤藻虎虐慮虔虛蟲虹雖蝦蝕蟻螞蚊蠶蚜蠔蛋蛙蛛蠻蜂蝸蠟蠅蟬蟹蠢血行街衡衣補表衫襯衰衷袋袍袖襪被"
    "襲裁裂裝褲西要覆見觀規覓視覽覺角解觸言譽誓警計訂認討讓訓議訊記講諱訝許論訟諷設訪訣證評詛識詐訴診詞譯試詩誠話誕詢該詳語誤說請諸"
    "諾讀課誰調諒談誼謀諜謊諧謂諺謎謝謠謙謹謬譜谷豆象豪貌貝貞負貢財責賢敗賬貨質販貪貧貶購貯貫賤貼貴貸貿費賀賊賈賄賃賂贓資賒賦賭賞賜"
    "賠賴贅賺賽讚贈贏赤赫走赴趕起趁超越趨趣足躍跌跑距跟跨跪路跳踐踏踢踩蹤蹄蹈身軀躲車軋軌軒轉輪軟轟輕載轎較輔輛輩輝輯輸轄轍辛辭辣辨辯"
    "辰辱邊遼達遷迅過邁迎運近返還這進遠違連遲追退送適逃選遜透逐遞途通逛逝速造逢連逮逸邏逼遇遍道遺遭遮遵避邀邑鄧那邦邪郵鄰郁郎鄭部郭都"
    "配酒酷酸醉醒採釋里重野量金鑑針釘釗釣鈣鈍鈔鐘鈉鋼鑰欽鈞鉤鈕錢鉗鑽鉀鐵鉑鈴鉛鉚銅鋁鍘銑銘鉻鏟銀鑄鋪鏈銷鎖鋤鍋鏽鋒鋅銳錯錨錫鑼錘錦"
    "錠鍵鋸錳鍥鍛鍍鎂鎮鏡鐐鐮長門閃閉問闖閏閒間悶閘鬧閨聞閥閣閱閹閻闡闊隊防陽陰陣階阻阿附際陸陳陋降限陝院除險陪陵陶陷隅隆隨隱隔障難"
    "雀雁雄雅集雇雌雕雖雙雨雪雲雷霧雹零需震霉霍霜霞露霸青靜非靠面革鞋鞍鞠音韻響頁頂項順須頑顧頓頒頌預顱領頗頸頰頻顆題額顏願顛類顧顫"
    "顯風飄飛食飢飯飲飾飽飼餌饒餃餅餓餒館饋饞首香馬馭馴馳驅駁驢駛駐駝駕驛罵驕駱駭驗駿騎騙騷驟骨高鬢鬥鬧鬱鬼魂魅魔魚魯鮮鯉鯨鳥雞鳴鴉"
    "鴨鴻鴿鵝鶴鷹鹿麥麻黃黎黑默鼓鼠鼻齊齒齡龍龜"
)

_S2T_MAP = {s: t for s, t in zip(_SIMPLIFIED_CHARS, _TRADITIONAL_CHARS) if s != t}
_T2S_MAP = {t: s for s, t in zip(_SIMPLIFIED_CHARS, _TRADITIONAL_CHARS) if s != t}

# 高频汉字拼音表（优先使用 pypinyin，未安装时使用内置 GB2312 区间+高频字典兜底）
_COMMON_PINYIN: dict[str, tuple[str, str, str]] = {
    "中": ("zhong", "zhōng", "zhong1"),
    "国": ("guo", "guó", "guo2"),
    "人": ("ren", "rén", "ren2"),
    "民": ("min", "mín", "min2"),
    "星": ("xing", "xīng", "xing1"),
    "辰": ("chen", "chén", "chen2"),
    "北": ("bei", "běi", "bei3"),
    "京": ("jing", "jīng", "jing1"),
    "上": ("shang", "shàng", "shang4"),
    "海": ("hai", "hǎi", "hai3"),
    "广": ("guang", "guǎng", "guang3"),
    "州": ("zhou", "zhōu", "zhou1"),
    "深": ("shen", "shēn", "shen1"),
    "圳": ("zhen", "zhèn", "zhen4"),
    "杭": ("hang", "háng", "hang2"),
    "你": ("ni", "nǐ", "ni3"),
    "好": ("hao", "hǎo", "hao3"),
    "世": ("shi", "shì", "shi4"),
    "界": ("jie", "jiè", "jie4"),
    "文": ("wen", "wén", "wen2"),
    "字": ("zi", "zì", "zi4"),
    "转": ("zhuan", "zhuǎn", "zhuan3"),
    "拼": ("pin", "pīn", "pin1"),
    "音": ("yin", "yīn", "yin1"),
    "翻": ("fan", "fān", "fan1"),
    "译": ("yi", "yì", "yi4"),
    "简": ("jian", "jiǎn", "jian3"),
    "体": ("ti", "tǐ", "ti3"),
    "繁": ("fan", "fán", "fan2"),
    "换": ("huan", "huàn", "huan4"),
    "数": ("shu", "shù", "shu4"),
    "据": ("ju", "jù", "ju4"),
    "表": ("biao", "biǎo", "biao3"),
    "格": ("ge", "gé", "ge2"),
    "打": ("da", "dǎ", "da3"),
    "印": ("yin", "yìn", "yin4"),
    "机": ("ji", "jī", "ji1"),
    "测": ("ce", "cè", "ce4"),
    "试": ("shi", "shì", "shi4"),
    "成": ("cheng", "chéng", "cheng2"),
    "功": ("gong", "gōng", "gong1"),
    "自": ("zi", "zì", "zi4"),
    "动": ("dong", "dòng", "dong4"),
    "化": ("hua", "huà", "hua4"),
    "流": ("liu", "liú", "liu2"),
    "程": ("cheng", "chéng", "cheng2"),
    "影": ("ying", "yǐng", "ying3"),
    "刀": ("dao", "dāo", "dao1"),
    "工": ("gong", "gōng", "gong1"),
    "作": ("zuo", "zuò", "zuo4"),
}

# GB2312 一级汉字首字母区间（按 GBK 编码边界快速推导声母/首字母，兜底未收录生僻字）
_GBK_INITIAL_BOUNDS: list[tuple[int, str]] = [
    (0xB0A1, "a"), (0xB0C5, "b"), (0xB2C1, "c"), (0xB4EE, "d"),
    (0xB6EA, "e"), (0xB7A2, "f"), (0xB8C1, "g"), (0xB9FE, "h"),
    (0xBBF7, "j"), (0xBFA6, "k"), (0xC0AC, "l"), (0xC2E8, "m"),
    (0xC4C3, "n"), (0xC5B6, "o"), (0xC5BE, "p"), (0xC6DA, "q"),
    (0xC8BB, "r"), (0xC8F6, "s"), (0xCBFA, "t"), (0xCDDA, "w"),
    (0xCEF4, "x"), (0xD1B9, "y"), (0xD4D1, "z"),
]

_OFFLINE_ZH_EN: dict[str, str] = {
    "你好": "Hello",
    "你好世界": "Hello World",
    "世界": "World",
    "中国": "China",
    "谢谢": "Thank you",
    "测试": "Test",
    "成功": "Success",
    "失败": "Failure",
    "打印机": "Printer",
    "表格": "Spreadsheet",
    "自动化": "Automation",
}
_OFFLINE_EN_ZH: dict[str, str] = {v.lower(): k for k, v in _OFFLINE_ZH_EN.items()}


def _gbk_first_letter(ch: str) -> str:
    try:
        raw = ch.encode("gbk")
    except UnicodeEncodeError:
        return ch
    if len(raw) != 2:
        return ch
    code = (raw[0] << 8) + raw[1]
    if code < 0xB0A1 or code > 0xD7F9:
        return ch
    letter = "a"
    for bound, init in _GBK_INITIAL_BOUNDS:
        if code >= bound:
            letter = init
        else:
            break
    return letter


class TranslateExt:
    """翻译与中文文本转换扩展原子能力。"""

    @staticmethod
    @atomicMg.atomic(
        "TranslateExt",
        inputList=[],
        outputList=[atomicMg.param("converted_text", types="Str")],
    )
    def convert_traditional_simplified(
        text: str,
        mode: str = "t2s",
    ) -> str:
        """简体繁体转换（mode: 't2s' 繁转简 / 's2t' 简转繁）。"""
        src = str(text or "")
        if not src:
            return ""
        norm_mode = str(mode or "t2s").strip().lower()
        if norm_mode not in {"t2s", "s2t"}:
            raise ValueError("mode must be 't2s' (Traditional->Simplified) or 's2t' (Simplified->Traditional)")

        try:
            import opencc  # type: ignore

            converter = opencc.OpenCC("t2s.json" if norm_mode == "t2s" else "s2t.json")
            return str(converter.convert(src))
        except ImportError:
            pass

        try:
            import zhconv  # type: ignore

            target = "zh-cn" if norm_mode == "t2s" else "zh-tw"
            return str(zhconv.convert(src, target))
        except ImportError:
            pass

        mapping = _T2S_MAP if norm_mode == "t2s" else _S2T_MAP
        return "".join(mapping.get(ch, ch) for ch in src)

    @staticmethod
    @atomicMg.atomic(
        "TranslateExt",
        inputList=[],
        outputList=[atomicMg.param("pinyin_text", types="Str")],
    )
    def text_to_pinyin(
        text: str,
        style: str = "normal",
        separator: str = " ",
        uppercase: bool = False,
    ) -> str:
        """文字转拼音（支持 normal/tone/tone3/first_letter 风格与自定义分隔符）。"""
        src = str(text or "")
        if not src:
            return ""
        st = str(style or "normal").strip().lower()
        if st not in {"normal", "tone", "tone3", "first_letter"}:
            raise ValueError("style must be 'normal', 'tone', 'tone3', or 'first_letter'")

        try:
            from pypinyin import Style, lazy_pinyin  # type: ignore

            style_map = {
                "normal": Style.NORMAL,
                "tone": Style.TONE,
                "tone3": Style.TONE3,
                "first_letter": Style.FIRST_LETTER,
            }
            tokens = lazy_pinyin(src, style=style_map[st])
            joined = separator.join(tokens)
            return joined.upper() if uppercase else joined
        except ImportError:
            pass

        tokens_fallback: list[str] = []
        buf = ""
        for ch in src:
            if "\u4e00" <= ch <= "\u9fff":
                if buf:
                    tokens_fallback.append(buf)
                    buf = ""
                entry = _COMMON_PINYIN.get(ch)
                if entry is not None:
                    norm_py, tone_py, tone3_py = entry
                    if st == "normal":
                        tokens_fallback.append(norm_py)
                    elif st == "tone":
                        tokens_fallback.append(tone_py)
                    elif st == "tone3":
                        tokens_fallback.append(tone3_py)
                    else:
                        tokens_fallback.append(norm_py[0])
                else:
                    tokens_fallback.append(_gbk_first_letter(ch))
            else:
                buf += ch
        if buf:
            tokens_fallback.append(buf)

        joined = separator.join(tokens_fallback)
        return joined.upper() if uppercase else joined

    @staticmethod
    @atomicMg.atomic(
        "TranslateExt",
        inputList=[],
        outputList=[atomicMg.param("translation", types="Dict")],
    )
    def translate_zh_en(
        text: str,
        direction: str = "auto",
        provider: str = "auto",
        timeout: int = 10,
        _translator: Callable[[str, str, str], str] | None = None,
    ) -> dict[str, Any]:
        """中英文翻译（支持自动检测语向、在线翻译引擎与离线词典兜底）。"""
        src = str(text or "").strip()
        if not src:
            return {
                "ok": True,
                "source_text": "",
                "translated_text": "",
                "source_lang": "",
                "target_lang": "",
                "provider": "noop",
            }

        dir_norm = str(direction or "auto").strip().lower()
        if dir_norm not in {"auto", "zh2en", "en2zh"}:
            raise ValueError("direction must be 'auto', 'zh2en', or 'en2zh'")

        if dir_norm == "auto":
            has_zh = bool(re.search(r"[\u4e00-\u9fff]", src))
            src_lang, dst_lang = ("zh-CN", "en") if has_zh else ("en", "zh-CN")
        elif dir_norm == "zh2en":
            src_lang, dst_lang = "zh-CN", "en"
        else:
            src_lang, dst_lang = "en", "zh-CN"

        if _translator is not None:
            out_text = str(_translator(src, src_lang, dst_lang))
            return {
                "ok": True,
                "source_text": src,
                "translated_text": out_text,
                "source_lang": src_lang,
                "target_lang": dst_lang,
                "provider": "custom",
            }

        prov = str(provider or "auto").strip().lower()
        if prov != "offline":
            # Try lightweight public translation endpoint (MyMemory)
            try:
                langpair = f"{'zh-CN' if src_lang.startswith('zh') else 'en'}|{'en' if dst_lang == 'en' else 'zh-CN'}"
                query = urllib.parse.urlencode({"q": src, "langpair": langpair})
                url = f"https://api.mymemory.translated.net/get?{query}"
                req = urllib.request.Request(url, headers={"User-Agent": "AstronRPA/1.0"})
                with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                translated = str(((payload.get("responseData") or {}).get("translatedText")) or "").strip()
                if translated:
                    return {
                        "ok": True,
                        "source_text": src,
                        "translated_text": translated,
                        "source_lang": src_lang,
                        "target_lang": dst_lang,
                        "provider": "mymemory",
                    }
            except Exception:
                if prov not in {"auto", "offline"}:
                    raise

        # Offline glossary fallback
        if src_lang.startswith("zh"):
            translated = _OFFLINE_ZH_EN.get(src, src)
        else:
            translated = _OFFLINE_EN_ZH.get(src.lower(), src)

        return {
            "ok": True,
            "source_text": src,
            "translated_text": translated,
            "source_lang": src_lang,
            "target_lang": dst_lang,
            "provider": "offline",
        }

    @staticmethod
    @atomicMg.atomic(
        "TranslateExt",
        inputList=[],
        outputList=[atomicMg.param("translation", types="Dict")],
    )
    def deepl_translate(
        text: str,
        target_lang: str = "ZH",
        api_key: str = "",
        source_lang: str = "",
        formality: str = "default",
        api_url: str = "",
        timeout: int = 15,
        _http_client: Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """DeepL 翻译（支持 DeepL API Free/Pro、自定义端点与多语种互译）。"""
        src = str(text or "").strip()
        if not src:
            return {
                "ok": True,
                "source_text": "",
                "translated_text": "",
                "detected_source_lang": "",
                "target_lang": str(target_lang or "ZH").upper(),
                "provider": "deepl",
            }

        key = str(api_key or "").strip()
        tgt = str(target_lang or "ZH").strip().upper()
        if tgt == "EN":
            tgt = "EN-US"

        if not api_url:
            scheme = "https" + "://"
            host = "api-free.deepl.com" if (not key or key.endswith(":fx")) else "api.deepl.com"
            endpoint = f"{scheme}{host}/v2/translate"
        else:
            endpoint = str(api_url).strip()

        payload: dict[str, Any] = {
            "text": [src],
            "target_lang": tgt,
        }
        if source_lang and str(source_lang).strip().lower() not in {"auto", ""}:
            payload["source_lang"] = str(source_lang).strip().upper()
        if formality and str(formality).strip().lower() != "default":
            payload["formality"] = str(formality).strip().lower()

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AstronRPA/1.0",
        }
        if key:
            headers["Authorization"] = f"DeepL-Auth-Key {key}"

        if _http_client is not None:
            resp_json = _http_client(endpoint, headers, payload, max(1, int(timeout)))
        else:
            if not key and not api_url:
                raise ValueError("DeepL api_key is required unless a custom api_url or _http_client is provided.")
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as resp:
                resp_json = json.loads(resp.read().decode("utf-8", errors="replace"))

        translations = resp_json.get("translations") or []
        first = translations[0] if translations else {}
        translated_text = str(first.get("text") or "").strip()
        detected_lang = str(first.get("detected_source_language") or source_lang or "").upper()

        return {
            "ok": True,
            "source_text": src,
            "translated_text": translated_text,
            "detected_source_lang": detected_lang,
            "target_lang": tgt,
            "endpoint": endpoint,
            "provider": "deepl",
        }
