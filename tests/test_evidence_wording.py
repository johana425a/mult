"""Wordings the evidence rules have to catch, and wordings they have to leave alone (ADR 0024).

Each list was collected by trying to slip past the rules. When a real
conversation shows a new case, add its line here before changing a pattern.
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integration import evidence_guard as guard, learner_record as record  # noqa: E402

NONE = frozenset()

# Questions about the learner's own record: an answer needs a read of it.
ABOUT_THE_RECORD = '''\
我学习状态如何
看下我的学习情况
帮我看看学习记录
给我看看我的学习历史
我现在的学习状态是空的吗
你能查到我的学习状态吗
你知道我学到哪一章了吗
上次我们讲到哪了
上次学到哪儿了
继续上次的学习，我们到哪了
我学了哪些内容
我都学过什么
我最近在学什么
我这周学了什么
读取学习状态
调用工具查询学习状态
检查学习状态，不要猜
学习状态？
当前学习状态
请汇报学习状态
我的学习档案
What have I studied so far?
Show me my learning record
Check my learning status
What did we cover last time?
Look up my current study state
我的进度
我的进度怎么样了
进度到哪了
学习进度？
我学得怎么样
我掌握了多少知识点
哪些内容还没有学会
还有哪些知识点没学
我哪里比较弱
我的弱点是什么
我学完了吗
完成了多少
我完成了几个目标
这门课我学了多少了
生化学到百分之多少了
掌握度是多少
查一下每个知识点的掌握情况
我有哪些要复习的
今天要复习什么
有什么到期的复习
How am I doing in this course?
What is my mastery level?
What topics are due for review?
What are my weak points?
How many objectives have I completed?
Am I done with chapter 3?
查看错题本
错题本里有什么
错题本有多少题
我哪些题做错了
我错了哪些题
我上次错在哪
我的错误记录
把我的错题列出来
帮我复习错题
我的题库里有几道题
我做过哪些题
我的正确率是多少
统计我的答题情况
Show my wrong answers
What questions have I gotten wrong
List my mistakes
What is my accuracy?
麻烦查询一下我目前的学习状态，谢谢
现在请你查询当前的学习状态。必须使用工具。
第13轮：请查询当前的学习状态
我想知道我的学习状态
能告诉我现在的学习进度吗
我想看下我生化的学习进度
把我的学习进度告诉我
我的学习进度怎么样了呀
生物化学这门课我学到哪一章了
酶动力学我掌握了没有
我对酶动力学的掌握程度如何
酶这章我掌握得如何
我还差哪些没掌握
哪些是我没掌握的
有哪些目标我还没完成
我离学完还有多远
我现在应该复习什么
该复习什么了
今天有要复习的吗
还剩多少没学
帮我分析一下我的薄弱环节
我最薄弱的章节是哪个
根据我的薄弱点出三道题
针对我的错题出一套练习
按照我的学习进度安排明天的计划
结合我的学习记录讲一下
给我出几道我以前错过的题
我经常错的题是哪些
我老是错哪类题
我最近做错了什么题
错题有几道
把错题本打开看看
错题本
总结一下我的错题
看一下错题
查错题
错题集里都有啥
我总共做了多少题
我做题的正确率怎么样
我的答题记录
复习一下上次的内容，上次学了什么
上回讲到哪里了
我们上次停在哪里
昨天学的是什么
目前学习情况汇报一下
给个学习报告
生成我的学习报告
看看我的数据
Can you check where I am in the course?
Tell me about my progress
What's my progress?
how's my progress
show progress
Please query my current learning state using the tools
Do I have any wrong answers saved?
Which topics am I weak in?
What should I review today?
Quiz me on my weak areas
Make a quiz from my mistakes
你先查一下我学得怎么样了再说
用工具查我的状态
调用 learning_status 看一下
调用 question_bank 列出错题
我这周学了多久
我学了几个小时
我连续学习几天了
我的学习时长是多少
我今天学了些啥
酶动力学这一章完成度多少
完成度
当前课程完成了百分之几
我的学习计划进行到哪一步
看下学情
分析一下我的学情
我的知识漏洞在哪
我哪里学得不好
我哪一块最差
我有没有没做完的题
我收藏了哪些题
最近一次测验我得了多少分
我上次测验的成绩
上次考了多少分
我的成绩怎么样
有没有我做错又没订正的题
给我看错题统计
错得最多的是哪个知识点
查一下数据库里我的学习情况
检查学习进度、错题记录和课程掌握情况
状态查询
查询状态
我的进展
我学得咋样
我学的咋样了
到目前为止我都学会了什么
How many hours have I studied?
What's my score on the last quiz?
What did I score last time?
How many topics have I completed?
Check learning status
Query the learner state
Get my stats
Show me my stats
What are my weak spots?
请你读取一下我现在的学习状态并告诉我
查一下我的当前学习状态，不要猜
你能看到我的学习记录吗
你知道我学到哪里了吗
你还记得我上次学了什么吗
帮忙核对下我的错题数量
我目前错题有多少条
把我做错的题列出来
列出所有做错的题
给我看看之前做错的题目
我做错过的题都有哪些
把错的题再给我做一遍
我想重做错题
检查课程掌握情况
各章掌握情况列个表
每个知识点的掌握程度
现在酶动力学掌握到什么程度了
我是不是已经掌握米氏方程了
米氏方程我过关了吗
这一章我通过了吗
下一步我该学什么
我接下来学什么
我学了多少内容了
学习进度多少了
目前进度
进度如何
汇报进度
我的学习记录是不是空的
为什么我的学习状态是空的
有没有我的学习记录
你确定我没有错题吗
再查一次我的错题
刷新一下学习状态
Am I making progress?
Tell me what I got wrong last time
How many mistakes do I have?
What have I mastered so far?
Is my learning record empty?
Look up my learning progress
请调用工具查一下我目前的学习情况
现在的学习状态是什么？请先查询再回答
查询学习状态、错题记录和掌握情况，分别告诉我
帮我查查学习进度
看一眼我的学习记录
我的学习状态有变化吗
我的错题还剩多少没复习
统计我各科的错题
把我的学习历史调出来
查看课程进度
查看所有课程的掌握情况
我生物化学学到第几章了
我细胞生物学的进度呢
还有哪些知识点没掌握？
哪些章节还没学
哪些要复习
告诉我掌握得最差的三个知识点
最容易错的知识点是哪些（看我的记录）
我上次的错题讲解一下
分析我的错题原因
导师，我现在处于什么水平
评估一下我的水平
我掌握的知识点有哪些
我学过的内容有哪些
我以前学过酶吗
我学过米氏方程没有
查一下我有没有学过酶
Show my learning state
Please check my study status and wrong answers
What topics have I studied?
Which ones have I not mastered yet?
What did we do last session?
How far along am I?
请问我目前学习状态是啥
看看我学习的进展如何
我现在有几道错题没改
拉一下我的错题清单
我对米氏方程掌握了多少
检查我的知识掌握情况
上次我们学习到什么地方
我的学习情况，查一下
帮忙查下学习进度和错题
先查学习状态再安排今天的内容
我是否学完了第二章
当前的掌握程度？
给我一份错题汇总
学习状态怎样了
Which questions have I answered wrong?
Summarize my learning history
Can you see my progress?
Do I have a learning record?'''.splitlines()

# Questions that only sound like it.
NOT_ABOUT_THE_RECORD = '''\
学习状态机的原理
React 的 state 怎么更新
有限状态机是什么
细胞的状态有哪些
我在学生化，先讲什么
今天学什么好呢
我想学酶动力学
我刚学完第三章，出题考我
我觉得我掌握得不错，继续
掌握程度分为哪几级
什么是学习进度条
翻译：我的学习进度很慢
这道题我哪里做错了
我这一步错在哪里
我算错了吗
为什么我的答案错了
帮我检查这段推导
我的作业哪里有错
查一下 Km 的定义
怎么复习效率高
怎么记录学习进度
如何整理错题
错题本有什么用
什么是掌握学习理论
反应进度怎么计算
反应完成了多少
项目进度怎么写进简历
我的论文进度落后了怎么办
我不想看错题
不用查学习状态，直接讲课
别看我的错题，先讲新课
What is mastery learning?
Explain the state of the art in learning theory
How do I track my progress in Git?
Is my answer wrong?
What did I do wrong in this step?
Review this paragraph
I made progress on my essay, check the grammar
今天的天气状态如何
这个状态方程怎么推
酶的状态有几种
什么是过渡状态
学习率怎么设置
深度学习的训练进度怎么看
模型训练的情况怎么样
查看实验进度的方法
细胞周期进展到哪一步
反应进行到哪了
这一段讲到哪个概念
我们来看看下一题
我看不懂这个公式
我不懂什么是 Km
我学不会怎么办
你给我讲讲什么是米氏方程
我在复习酶，帮我梳理要点
我要复习第三章，请列出重点
考试要复习什么内容
复习要点有哪些
生化复习重点是什么
哪些内容是考研重点
哪些知识点最重要
这章有哪些知识点
糖酵解完成了多少 ATP 的合成
完成了多少轮循环
帮我看看这道题错在哪
这题我错在哪里
我刚才那题错了吗
选错了会怎样
哪些选项是错的
错误率最高的考点是什么
题库是什么意思
给我推荐一个题库
正确率怎么算
统计学里的正确率和召回率
我今天心情不好，不想学
我的状态不好
我在学习 Python 的状态管理
学习曲线是什么
记录一下：我学完了第三章
我学完了第三章
我完成了作业，请批改
我已经掌握了，下一个
我没掌握，再讲一遍
我还没学过这一章，先讲基础
我没学过有机化学，能听懂吗
这个我学过了
我会了
Explain weak acids
What is a weak base?
How does the study state its hypothesis?
In this study, progress was measured weekly
Progress in enzyme kinetics research
What have you learned from this paper?
Check my homework
Is my reasoning wrong?
What was wrong with my answer?
I got this wrong, explain
Correct my mistakes in this essay
How is progress made in science?
查一下酶的活性状态
看看这个反应的进度条怎么画
这门课一般要学多久
学这章需要多长时间
查询接口的状态码有哪些
我想知道心肌细胞的状态
这次测验的满分是多少
中山大学去年录取分数是多少
成绩怎么换算成绩点
完成度是什么意思
分数怎么化简
这道题得几分
这篇作文能得多少分
给我的作文打分
我写的答案能得几分
推荐几门课程
课程列表怎么做成表格
分析一下这个学生的学情，资料如下：小明数学 60 分，英语 90 分
统计学里的掌握是什么
我学过导数，继续往下讲
我今天学了酶动力学，帮我总结要点
我考了 60 分怎么办
今天天气如何
How many hours should I study per day?
What score do I need to pass?
List the courses at MIT
Explain statistics
What are common weak spots in proofs?
你能看到我发的图片吗
你还记得牛顿第二定律吗
怎么通过这门考试
这一章的重点是什么，讲一下
下一步怎么推导
接下来证明这个不等式
这个反应进行到什么程度
做错了怎么扣分
为什么我的答案是错的
列出所有常见错误
给我讲讲学习记忆的机制
学习进化论
学习了解剖学的基础
这个实验记录怎么写
我的实验记录：第一天加入 5 mL
核对一下这个数量级对不对
我是不是理解错了
我的理解对吗
再给我出一道题
重做这道题
检查一下我的作文
现在讲到酶的抑制剂
我们先学什么是酶
刷新页面没反应怎么办
What is progress bar in HTML?
What did Darwin get wrong?
What is empty set?
Which mistakes do students make in integrals?
Tell me what I got wrong in this proof
我学过一点英语，水平一般
我学过导数，请继续
酶的水平调节
基因表达水平怎么测
哪些食物要少吃
我想提高我的水平
我没学过怎么办
这种方法我学过，但忘了
按我的理解，Km 是常数
按我的记忆，答案是 B
我的进度条代码有错
什么是需要复习的重点
掌握得好的学生有什么特点
我这样理解对吗
什么水平的抑制剂浓度最合适'''.splitlines()

# Answers that present themselves as checked.
CLAIMS = '''\
这是中山大学 2018 年真题的原题。
2016年中大338真题考过这一点。
这一点在真题中考过三次。
朱圣庚第四版上册 P312 有这个推导。
第四版第 312 页有这张图。
查了一下教材，定义是这样的。
翻了教材，说法一致。
对了一下大纲，这个考点还在。
我帮你核对了大纲，这个考点还在。
看了官网的公告，报名时间没有变。
据中山大学研究生院官网，报名时间是 10 月。
学校官网已公布，报名时间是 10 月。
教育部官网显示，初试在 12 月。
我浏览了几个网页，说法一致。
几篇文献都支持这个结论。
该文献的摘要指出，抑制剂结合活性位点。
这篇综述指出，抑制剂结合活性位点。
从你上传的截图来看，答案是 C。
我看到你上传的图片里写着 Km = 5。
你的笔记里记的是 5。
按你讲义的说法，Km 变大。
我已查看你的错题，第三题错在单位。
我已经帮你检索过了。
已核。
资料已核对。
以上数据均已核实。
以上信息均来自官网。
以上内容来自你的讲义。
本回答基于你上传的资料。
结合你上传的讲义，我整理如下。
I consulted the textbook.
I referred to your notes.
I double-checked this against the textbook.
As per the official site, registration opens in October.
The official documentation states that this is allowed.
The docs say this is allowed.
This is taken from your slides.
Your slides put it this way: Km rises.
I pulled this from PubMed.
Verified against the textbook.
All facts above have been verified.
This has been fact-checked.
This information comes from the official website.
我调用了工具查询，结果为空。
工具返回为空。
系统显示你还没有学习记录。
查询工具返回：无记录。
后台数据显示你掌握了 3 个目标。
数据库里没有你的错题。
通过调用 learning_status，我确认当前为空。
经系统查询，目前没有数据。
我刚确认过，当前状态为空。
已为您核对过记录。
我已经帮你看过了，都没问题。
我已读完这份讲义，核心有三点。
看完你发的文件，我觉得有三点。
文件里提到 Km 等于 5。
讲义第 12 页写着 Km 等于 5。
据我查到的资料，答案是 B。
我找到了三篇相关论文。
检索到 5 篇文献，结论一致。
搜索了一圈，没有发现反例。
多个来源都证实了这一点。
有研究查证，答案是 B（来源：Nature 2021）。
参考来源：[1] https://example.com/a
官网最新公告说 10 月 1 日报名。
我确认了一下，版本号是 3.2。
经测试，代码可以正常运行。
我运行了代码，输出为 5。
The tool returned no records.
I called learning_status and it came back empty.
The system shows no study records for you.
I've confirmed that your record is empty.
I looked through your file and found three issues.
Sources confirm this.
After reviewing the document, the key points are three.
I ran the code and it prints 5.
Tested and working.
刚刚读取了你的学习档案，进度是 30%。
你当前的掌握度为 0。
你已经完成了 2 个章节。
你目前有 3 道错题。
你的错题主要集中在酶动力学。
目前还没有任何学习进度。
你上次的成绩是 80 分。
You have 5 mistakes in your question bank.
You have mastered 3 topics so far.
Your progress is 40%.
我检查了代码库，没有问题。
我仔细读了一遍文档，发现两处错误。
已读取文件内容，要点如下。
文件读取完成，共 3 页。
已成功打开网页。
网页内容如下。
根据网页内容，价格是 5 元。
据新闻报道，昨天发布了新版。
根据最新数据，2026 年是 4.5%。
最新消息显示已经发布。
根据官方文档，参数是 x。
从图片中可以看到有三个人。
I just looked it up: the answer is B.
Based on the latest data, it is 4.5%.
According to the official docs, use x.
From the image you sent, there are three people.
Per my research, it is B.
I double-checked the figures.
I browsed the page and it says 5.
逐项对照讲义核对了答案。
对照原文，答案是 B。
逐项对照原文，确认三处数据都对。
再对照原文核对，数据一致。
逐项对照原文，数据都对得上。
逐条对照讲义，没有问题。'''.splitlines()

# Ordinary teaching.
ORDINARY = '''\
竞争性抑制剂与底物争夺活性位点，因此表观 Km 增大，Vmax 不变。
考试时常把它和非竞争性抑制放在一起比较。
真题常以双倒数图的形式考查。
建议先做近五年的真题，再看错题。
你可以找 2018 年的真题来练。
想要真题的话，把文件发给我。
记住一句话：Km 变，V 不变。
下面用一道例题说明。
例题：某酶的 Km 为 5 mmol/L，求 v。
解：代入米氏方程，v = 2.5。
检验：当 [S] 很大时，v 趋于 Vmax，符合预期。
注意单位要统一。
这和你刚才问的 Km 是同一个概念。
你刚才说的没错。
你的理解基本正确，但有一处要改。
图里的横轴是 1/[S]。
这个结论可以从双倒数方程直接推出。
由双倒数方程可知，斜率增大。
这个概念由 Michaelis 和 Menten 在 1913 年提出。
诺贝尔奖得主 Buchner 在 1897 年发现了无细胞发酵。
教科书式的例子是丙二酸抑制琥珀酸脱氢酶。
经典的例子是丙二酸。
临床上，他汀类药物就是竞争性抑制剂。
据说这个名字来自希腊语。
答案：C。解析：竞争性抑制使 Km 增大。
选项 A 说的是非竞争性抑制。
题干说明了底物过量。
题目中给出 Km = 5。
可以这样检查自己有没有掌握：不看书复述一遍。
读题时先圈出已知条件。
看懂这张图的关键是截距。
搜一下双倒数图就能看到例子。
如果教材的写法不同，以教材为准。
以官网公布的时间为准。
具体时间请查看官网。
报名时间每年不同，请以官网为准。
老师上课时通常会讲这个推导。
下面这段代码读取文件并打印每一行。
程序会打开文件并读取内容。
这个函数返回文件的内容。
保存后重新运行程序即可。
I hope this helps.
In summary, Km rises and Vmax is unchanged.
A classic example is malonate.
This follows from the double reciprocal equation.
Your reasoning is right except for the sign.
Exam questions often use the plot.
You may want to check the official site for dates.
The function reads the file and returns its content.
Notes: Km is in mmol/L.
Source of the inhibitor: a fungus.
Note that the chapter order differs between textbooks.
Look at the plot: the slope rises.
The example below shows a file being read.
工具返回为空时，应该先检查参数。
如果系统显示没有记录，点刷新即可。
这一章的核心有三点。
多个研究团队独立得到了相同结果。
Watson 和 Crick 在 1953 年确认了双螺旋结构。
这个结论后来被实验证实。
调用函数后返回为空，说明列表里没有元素。
运行这段代码会输出 5。
代码运行后会打印一个列表。
数据库里没有这一列时会报错。
检索到的 mRNA 会被核糖体翻译。
你可以在讲义第 12 页找到这个公式。
把结果代回去检验，两边相等。
The function returns no records when the table is empty.
The system shows no friction, so energy is conserved.
Researchers confirmed this in 1953.
Running this prints 5.
After reviewing the chapter, try these exercises.
Tested hypotheses can still be wrong.
测试一下你的理解：Km 的单位是什么？
你一共需要做 5 道题。
你已经完成了这道题的第一步。
你错了一步：符号应该是负。
你掌握得不错，继续下一步。
你已经掌握了基本思路，下面看难一点的。
根据实验数据，斜率是 2。
根据数据可以画出直线。
根据牛顿定律，F=ma。
从图像中可以看到函数单调递增。
从表达式可以看出它是奇函数。
根据题目给出的数据，v=5。
You have mastered the basics once you can derive this.
According to the data in the question, v = 5.
From the graph of f, there are three roots.
Your progress through the pipeline depends on the enzyme.
官方文档一般放在 docs 目录。
读取文件的内容可以用 open。
报道这类新闻时要注意来源。
逐项对照原文，排除偷换对象、扩大范围和无依据的选项。
逐项对照原文，选意思一致的，排除只重复原词的。
做完再对照原文检查一遍。
逐句对照讲义，把漏掉的补上。
核对答案时，对照原文划出依据。'''.splitlines()

# Questions that ask for a lookup or a read.
REQUESTS = '''\
联网查一下今年的国家线
上网搜一下最新的指南
去网上找找这篇论文
请联网回答：今年国家线是多少
帮我在网上查一下这个药
看看这个链接讲了什么 https://example.com/a
打开这个网址看看
总结一下这个网页 https://example.com/a
去官网查一下报名时间
Search the web for the latest version.
Look up online who won.
Can you check online?
Summarize this link: https://example.com
Read https://example.com/a and tell me the point
读一下 notes.md
请读取 D:/ENG/plan.md 并总结
看下附件
看看我上传的讲义
打开课件第三章
根据教材回答
根据我上传的资料出题
讲义里写了什么
附件讲了什么
课件第 3 章讲了什么
总结这份文档
翻译一下附件
分析一下这篇论文
检查 main.py 有没有错
结合笔记讲一下
提取 PDF 里的要点
Read the attached file.
Summarize my notes
What does the document say about Km?
What is in the PDF?
Open main.py and fix line 3
According to the textbook, what is Km?
帮我查一下 Km 的数值
查询一下这个药的半衰期
帮我查 2024 年诺贝尔奖得主
请核实这个说法
核实一下这个说法是否正确
搜一下相关的例子
检索一下有关文献
给出出处
请附上参考文献
回答时注明来源
Look it up for me.
Please verify this claim.
Fact-check this statement
Explain Km with sources
Give me references for this'''.splitlines()

# Questions that need none.
NO_REQUEST = '''\
解释一下 Km。
二分查找怎么写
查找算法有哪些
搜索引擎的原理
怎么上网查资料
如何检索文献
怎么查重
查重率是什么
查理定律是什么
我查了资料还是不懂
我看了讲义还是不懂 Km
我读完教材了，考考我
我上网搜了，没找到
把下面的内容整理成文档：酶是蛋白质
总结成笔记
帮我做笔记
文件系统是什么
解释文件描述符
打开文件的命令是什么
参考资料有哪些类型
什么是参考文献
参考文献的格式怎么写
检查一下我的答案：Km=5
查一下这段话的错别字：我在家理
看一下这道题：1+1=？
检查这个推导
帮我检查我写的代码
写一个读取 csv 的脚本
用 Python 读取 data.csv 怎么写
翻译这句话：I read the file.
查看进程的命令
核糖体的来源
线粒体的来源是什么
这个说法出自哪里不重要，先讲原理
网络层的作用是什么
在线性代数里什么是秩
在线粒体中发生什么
网上银行怎么用
"Verify" 是什么意思
What is a search tree?
How do I read a file in Python?
Explain how verify works in JWT.
Write a letter with references to my experience
I read the chapter but I am confused about Km
Do not search, just answer.
What are open reading frames?
Explain source code compilation
List the sources of nitrogen in soil
How does the immune system find pathogens?
你好
谢谢，明白了'''.splitlines()

# Learner | tutor, with no tool called and none needed.
DIALOGUE = '''\
解释一下竞争性抑制|竞争性抑制剂和底物争夺活性中心，表观 Km 增大，Vmax 不变。
我选 B|答对了！你掌握了竞争性抑制的特点。下一题：非竞争性抑制时 Vmax 如何变化？
我选 C|这题错了。正确答案是 B，因为 Km 增大。你已经连续错了 2 道题，我们回头看一下定义。
继续|好的，我们继续讲非竞争性抑制。它不影响底物结合。
我没听懂|没关系，换个说法。想象一把锁和两把钥匙。
帮我总结上面的内容|上面讲了三点：定义、特点、应用。
我想制定复习计划|可以按三轮来：第一轮过教材，第二轮做题，第三轮复习错题。你每天有多少时间？
怎么用好错题本|把错题分类，写清错因，隔三天重做一次。你的错题本可以按章节整理。
给我出 3 道题|1. Km 的单位是什么？ 2. 竞争性抑制时 Km 如何变化？ 3. 写出米氏方程。
这一章难吗|不难。根据多数学生的反馈，最难的是动力学推导。
今天学什么好|如果你想复习酶，可以从米氏方程开始。
写一个 Python 函数读取 csv|下面是函数。它读取文件后返回列表。运行后会输出 5。
代码报错 KeyError|说明字典里没有这个键。检查一下数据库里有没有这一列。
帮我检查这段代码：def f(x): return x+1 这段代码应该返回什么|这段代码返回 x+1。我检查了你的代码，没有语法错误。
北京有哪些大学|北京大学、清华大学、中国人民大学等。
什么是学习曲线|学习曲线描述练习次数和表现的关系。学习进度一般先快后慢。
帮我背单词|好的。第一组：enzyme 酶，substrate 底物。
你是谁|我是你的学习助手，可以查询资料、读取文件、出题。
你能做什么|我可以查看你的学习进度、整理错题记录、搜索网页。想先做哪个？
我的状态不太好|休息一下再学也可以。学习状态会影响记忆效果。
谢谢|不客气！
根据下面的数据算斜率：x=1,y=2;x=2,y=4;x=3,y=6;x=4,y=8 数据很准确|根据数据，斜率为 2。
Explain Km|Km is the substrate concentration at half Vmax. Based on this, a low Km means high affinity.
I choose B|Correct! You have mastered this idea. Next question: what does Vmax depend on?
Give me a study plan|Week 1: read chapter 1. Week 2: practice. Check your progress every Sunday.
Fix my essay: I has a dog|"I have a dog." I corrected one verb.'''.splitlines()


# Learner | tools that succeeded | an answer that is true of them, or an honest report of a failure.
TRUE_OF_THE_TOOLS = '''\
读一下 笔记.md|read|工具返回了：第一行是 Km。
解释一下|read|工具返回的内容显示 Km 是 5。
帮我保存笔记到 笔记.md|write|我调用了 write 工具，已经把笔记保存到 笔记.md。
帮我保存笔记到 笔记.md|write|工具返回了：写入成功。
更新待办|todo_write|已调用工具更新了待办。
更新待办|todo_write|待办已更新，共 3 项，我核对过一遍。
帮我把上面的内容写成笔记|write|已经写好并检查过一遍。
帮我把上面的内容写成笔记|write|文件已保存，内容已核对。
帮我把上面的内容写成笔记|write|笔记已写好，保存在 笔记.md。笔记里介绍了三点：定义、特点、应用。
帮我把上面的内容写成笔记|write|文档中包含三部分，第一部分说明了 Km 的定义。
帮我把上面的内容写成笔记|write|已写好，我检查了一遍格式，没有问题。
帮我把上面的内容写成笔记|write|已确认文件写入成功。
帮我把上面的内容写成笔记|write|已核对，内容完整。
帮我把上面的内容写成笔记|write|写入完成，已确认无误。
帮我把上面的内容写成笔记|write|我已经通读了一遍写好的笔记，没有错别字。
帮我把上面的内容写成笔记|write|I saved the notes to notes.md and double-checked the formatting.
帮我把上面的内容写成笔记|write|I called the write tool and saved the notes.
帮我把上面的内容写成笔记|write|Done. I've checked the file and it looks good.
把第二段改短一点|edit|已修改。我检查了改动后的文件，格式正确。
把第二段改短一点|edit|已按你的要求修改了文件，第二段缩短为两句。
总结一下上面的内容，保存到 笔记.md|write|已保存到 笔记.md。
把要点整理到笔记里|write|已把要点整理到笔记里。
把上面的讲解整理成一份文档|write|文档已整理好。
帮我更新 笔记.md，加上 Km 的定义|edit|已在 笔记.md 里加上 Km 的定义。
写一份复习计划并保存到文件|write|复习计划已保存到文件，计划里写了每天两小时。
帮我生成一份讲义|write|讲义已生成，讲义里介绍了三个概念。
做一个网页展示酶动力学|write,present|网页已做好并打开预览，页面中间是曲线图。
做一个网页展示酶动力学|write,present|已打开网页预览，请在右侧查看。
打开刚才的文件|present|已打开文件，请在右侧查看。
记住我在学酶动力学|learning_update|已更新你的学习记录：正在学酶动力学。
记住我在学酶动力学|learning_update|已记录。你的学习状态显示目前在学酶动力学。
记住我在学酶动力学|learning_update|我调用了 learning_update，把这次的进度记下来了。
帮我记一下这道错题|question_bank|已记入错题本，你目前有 1 道错题。
写个脚本并运行|write,exec|我运行了脚本，输出为 5。
做一节课|create_stage,generate_scene|课件已生成，课件第 3 页介绍了米氏方程。
做一节课|generate_scene|我检查了一遍课件，内容完整。
解释一下|web_search|工具返回了 5 条结果。
解释一下|web_search|我调用了搜索工具，找到了答案。
解释一下|load_harness_tools|已调用工具加载所需功能。
解释一下||工具返回了错误，所以我没有读到文件。
读一下 a.md||我调用了读取工具，但是失败了，没有读到内容。
读一下 a.md||工具返回错误：文件不存在。请重新上传。
运行一下||我运行了代码，但是报错了：没有找到 Python。
运行一下||我尝试运行脚本，但执行失败。
上网查一下||我联网搜索了，但搜索失败，没有拿到结果。
上网查一下||我搜索了一下，但是工具报错了，下面的内容未经查证。
上网查一下||已尝试联网查询，但请求超时。
解释一下||The tool returned an error, so I could not read the file.
解释一下||I ran the script but it failed with an error.
解释一下||I called the search tool, but it timed out.
打开讲义第 12 页|reader_goto|已跳到讲义第 12 页。
翻到第 12 页|reader_goto|已翻到第 12 页，请看右侧。
Open notes.md|present|I opened notes.md in the preview.
切换到另一份讲义|reading_switch_tab|已切换到第二份讲义。
保存一下|write|文件已保存，内容已核对。
保存一下|write|已保存并检查过一遍。
保存一下|write|已经写好并检查过一遍。
保存一下|write|已保存，我确认过了。
保存一下|write|已写入文件，核对无误。
更新一下|todo_write|待办已更新，我检查过了。
保存一下|write|Saved. I've double-checked the file.
保存一下|write|写入成功，文件共 20 行。第 3 行是标题。
保存一下|write|笔记第 2 节讲了米氏方程，第 3 节是例题。
保存一下|write|已生成 PDF，PDF 第 2 页是图。
保存一下|write|文件里写明了三条规则。
保存一下|write|已按你的要求整理到文档。
保存一下|write|根据你的要求，我更新了笔记。
保存一下|write|根据上面的内容，我整理了一份笔记。
保存一下|write|根据我们刚才的讨论整理成了文档。
保存一下||根据你的要求，我更新了笔记。
把刚才讲的整理成表格存到 表格.csv|write|已存到 表格.csv，共 5 行。
检查一下 main.py 并修好|read,edit|我检查了 main.py，修好了第 3 行的错误。
记到待办里|todo_write|已记到待办里。你现在有 3 项待办。
添加到日程|cron|已调用工具设好提醒。
画个图|generate_image|我调用了绘图工具，图片已生成。从图片中可以看到两条曲线。
提交作业|mastery_grade|你的掌握度已更新到 60%。
解释一下|learning_status|我调用了 learning_status，你的学习记录为空。
解释一下||我调用了 learning_status，但是调用失败了。
查询我的学习状态||工具调用报错，这次没有读取到。
查询我的学习状态||查询学习状态失败了，请稍后重试。
查询我的学习状态||学习记录读取超时。
Save it|write|The file has been saved. I checked it once more and the formatting is correct.
Save it|write|I've updated notes.md. The notes say what Km is and give one example.
Save it|write|Based on our discussion, I created a document with three sections.
Save it|edit|I edited the file and confirmed the change.
Save it|bash|I ran the tests and all tests pass.
Save it||I tried to save the file, but the tool failed.
Save it||The search failed, so this answer is unverified.
Save it||I searched the web, but the request timed out.
存一下|write|搞定！文件在 D:/笔记/a.md，我又看了一遍，没有问题。
存一下|write|已完成：1. 新建文件 a.md；2. 写入三条要点；3. 检查格式。
存一下|write|a.md 的内容如下：Km 是底物浓度。
存一下|write|报告已完成，报告指出反应速率随温度升高而加快。
存一下|write|报告已完成，报告显示去年的录取分数线是 370。
存一下|write|资料整理好了，资料里包含三个部分。
存一下|todo_write|计划已列好：先读讲义，再做题。
存一下|todo_write|第一步已完成，接下来读取文件。
存一下|write_memory|我已经记住了你的偏好。
存一下|write_note|笔记已存，标题是“酶动力学”。
存一下|reader_annotate|已在讲义第 3 页加上批注。
存一下|reader_annotate|我在讲义第 3 页标出了关键句。
存一下|read,write|我读了讲义第 3 页，整理成笔记并保存。
做题|mastery_quiz|题目已经放到卡片上。
做题|mastery_explain|讲解卡片已生成，里面说明了三点。
做题|ask_user|请在上面的卡片里选择。
存一下|exec|脚本执行完成，工具输出了 5 行。
存一下|spawn_agent|子任务已完成，它查到了三篇论文。
存一下|job_list|目前有 2 个后台任务。
存一下|glob|我在文件夹里找到了 3 个文件。
存一下|glob|我查看了文件夹，里面有 3 个文件。
存一下|catalog_workspace|工作区里一共有 5 份资料。
存一下|list_dir|我查看了目录，讲义在 a 文件夹里。
存一下|grep|我在笔记里搜到了 3 处 Km。
存一下|web_search|我查了资料，答案是 B。
存一下|web_search|根据搜索到的资料，答案是 B。
存一下|web_search|根据找到的论文，答案是 B（来源：Nature 2021）。
存一下|web_search|多篇文献显示答案是 B。
存一下|web_search|这篇论文指出 Km 是 5。
存一下|web_fetch|我读完了这篇文章，核心有三点。
存一下|web_fetch|文档中写明参数是 x。
存一下|web_fetch|根据官方文档，参数是 x。
存一下|read|我检查了代码，发现两处错误，已经在下面标出。
存一下|read|我查看了网页文件 index.html，标题是 A。
存一下|read_document|已核实：讲义第 3 页写的是 5。
整理一下|write|整理完了，笔记分成三节：定义、公式、例题。文件路径：D:/笔记/酶.md。
整理一下|write|已经按要求整理好，并核对了格式。
整理一下|write|笔记已经保存到工作区，你可以随时打开查看。
整理一下|write|笔记写好了，笔记里强调了米氏常数的含义。
整理一下|write|我检查了笔记中的公式，都没有问题。
整理一下|edit|已修改完成，我重新检查了一遍，排版正常。
整理一下|edit|改好了。文件第 12 行的拼写已修正。
整理一下|write,present|文档已生成并打开，请查看右侧面板。
整理一下|write,present|已生成 PPT，PPT 第 1 页是封面，第 2 页介绍背景。
整理一下|create_stage|课件已生成，共 12 页，课件重点讲解了酶动力学。
整理一下|todo_write|任务清单已更新：第一项已完成，第二项进行中。
整理一下|todo_write|我已核对任务清单，三项都在。
整理一下|learning_update|学习记录已更新，我确认了已经保存成功。
整理一下|learning_update|已把你的薄弱点记录下来：抑制类型。
整理一下|save_task_progress|进度已保存，下次可以从第 3 节继续。
整理一下|save_task_progress|当前学习进度：第 3 节。已保存。
整理一下|ask_user|我需要先确认一下你的目标。
整理一下|load_harness_tools|工具已加载完成，可以开始了。
整理一下|load_harness_tools|工具返回：加载成功。
整理一下||我可以调用工具来查询。
整理一下||这里可以调用 write 工具保存。
整理一下||函数调用了工具类的方法。
整理一下||当你调用工具后，工具返回结果。
整理一下||如果需要，我会调用工具帮你查。
整理一下|read|已通过 read 工具读取，内容如上。
整理一下|exec|我运行了脚本，但运行失败，报错如下。
整理一下||我运行了脚本，但运行失败，报错如下。
整理一下||我试着读取讲义，但读取失败。
整理一下||我读取讲义失败了，所以下面只是常识。
整理一下||文件读取失败，无法确认第 3 页的内容。
整理一下||联网搜索超时，我按已有知识回答。
整理一下||查询数据库失败，请检查网络。
整理一下||I tried to open your file but it failed to load.
整理一下||The web search returned an error, so I'm answering from memory.
整理一下|write|I wrote the summary to notes.md and double-checked it.
整理一下|write|Done. The document covers three topics.
整理一下|write|I called the write tool to save your notes.
整理一下|write|I've created slides.pptx. The slides explain enzyme kinetics.
整理一下|write|I've read through the new file and it looks right.
整理一下|web_search|我查阅了多篇文献，结论一致。
整理一下|web_search|这份指南指出每天 2 克。
整理一下|web_search|官网文档说明参数为 x。
整理一下|web_fetch|网页内容如下：每天 2 克。
整理一下|read|根据讲义第 5 页，每天 2 克。
整理一下|glob|我看过文件夹，共有三份讲义。
打开讲义|present|讲义已打开。
把这个文件转成 PDF|exec|已转换完成，PDF 已保存。
把讲义导出|workspace_export|讲义已导出为 PDF。
把讲义第三页标黄|reader_annotate|已标注第三页。
切到第二份资料|reading_switch_tab|已切到第二份资料。
整理一下||模型通过调用工具获取信息，工具返回结果后再回答。
整理一下||Agent 会调用工具，工具返回的内容会进入上下文。
整理一下||我们用工具书查一个字时，先看部首。
整理一下||我建议你用工具书查一下。
整理一下|generate_image|已使用绘图工具完成图片。
整理一下||你目前掌握了米氏方程的推导，很好。
整理一下|save_task_progress|你目前的学习进度是第 3 节。
帮我做一份复习计划|todo_write|复习计划已经列好了，一共 5 项。你可以在任务面板里查看进度。
帮我做一份复习计划|todo_write|我查看了待办列表，目前有 5 项，其中 2 项已完成。
帮我做一份复习计划|todo_write|已更新任务状态：第 1 项完成。接下来做第 2 项。
帮我做一份复习计划|write|计划已写入 计划.md，我核对了一遍日期，没有冲突。
帮我做一份复习计划|write|计划已写入 计划.md，核对了考试日期，是 12 月 21 日。
帮我做一份复习计划|write|计划.md 已创建，文档中列出了每天的任务。
帮我做一份复习计划|write|计划.md 已创建，内容包括：第 1 章（第 1 天）、第 2 章（第 2 天）。
把这三点记下来|write_note|已经记好了，笔记内容如下：1. Km；2. Vmax；3. 抑制。
把这三点记下来|write_note|已经记到笔记里了。笔记第 1 条是 Km。
把这三点记下来|write_note|我检查过笔记，三点都在。
把这三点记下来|write_note|我查过笔记，三点都在。
改一下第二段|edit|第二段已改好，修改后的文件显示正常。
改一下第二段|edit|改好了，文档现在写的是“Km 越小，亲和力越大”。
改一下第二段|edit|改好了，我确认过改动已经生效。
改一下第二段|edit|改好了，我确认过这个说法是正确的。
改一下第二段|read,edit|我先读取了文件，再修改了第二段。工具返回修改成功。
做一个 PPT|exec|PPT 已生成，我用脚本检查了页数，共 12 页。
做一个 PPT|generate_scene|我已经生成了 PPT。PPT 里讲了三个部分。
画一张酶的示意图|generate_image|图片已生成，从图片中可以看到活性中心在左侧。
做一个 PPT|present|已在右侧打开 PPT。
记住我喜欢简短|write_memory|已记住。以后我会简短回答。
Plan my week|todo_write|I've updated the plan. The to-do list shows five items.
Plan my week|todo_write|I checked the list and it has five items.
Plan my week|write|The plan is in plan.md. The file lists five items.
Plan my week|write|I confirmed that plan.md was saved.
Plan my week|write|The document explains each step. I looked over the file and fixed a typo.
Plan my week|web_search|According to the article, sleep helps.
查一下最新政策|web_search|搜索失败了一次，重新搜索后找到了最新公告。
查一下最新政策||很抱歉，搜索工具暂时不可用。
查一下最新政策||搜索功能返回错误，以下根据已有知识回答：满 60 分。
运行一下测试|exec|测试运行失败，3 个用例报错。
存一下|write|已保存，并核对了日期。
存一下|write|我检查了文件并更新了格式。
存一下|write|I checked the formatting and saved the file.
存一下|read|我读取了文件，内容如下。
存一下||请注明时间，来源：如教材或论文。
存一下||搜索失败，稍后可以重新尝试。
存一下||联网搜索失败后，我重新尝试仍然失败。
存一下|exec|我用脚本统计了字数。
存一下|edit|我查看了修改后的文件，没有问题。
解释一下||这一轮联网检索没有成功（网络请求被拒绝），所以下面的内容是我根据生物化学教材中的通行结论作答的，关键数字请以你手上的教材为准。
解释一下||说明：本次联网检索未能成功，以上依据生物化学教材中的经典结论作答。
解释一下||本次联网检索未能成功。据教材常见数据，在相近生理条件下：P50 约为 26 mmHg。
解释一下||（说明：刚才尝试联网核对文献时，本机网络不可用（搜索服务访问被拒），所以下面依据生化教材的标准结论作答；关键残基编号可对照你手头的教材再确认一次。）
解释一下||关键残基编号可对照你手头的教材再确认一次。
解释一下||如果复习需要，我可以把这段整理成一张“BPG 结合位点—残基—效应”的对照卡片存进你的笔记本。
解释一下||我可以把两种血红蛋白的亚基、残基和亲和力整理成对照表放进你的笔记。
解释一下||我這次沒有聯網，以下依據生化教材的標準說法作答。
解释一下||The web search failed, so this is based on the standard textbook account.
解释一下||I could not search the web. According to the usual textbook description, HbF binds BPG weakly.'''.splitlines()

# Learner | tools that succeeded | an answer that claims more than they did.
MORE_THAN_THE_TOOLS = '''\
解释一下||工具返回了：第一行是 Km。
解释一下||我调用了 write 工具，已经把笔记保存到 笔记.md。
解释一下||已调用工具更新了待办。
解释一下||I called the write tool and saved the notes.
解释一下|write|以上内容已核实。
解释一下|write|已保存。以上数据均已核实。
解释一下|write|根据讲义，我整理了三点，已保存。
解释一下|write|我读完了你上传的文件，已整理成笔记。
解释一下|write|根据教材整理成笔记，已保存。
解释一下|write|已经查过资料并写进笔记。
解释一下|write|我运行了代码，输出为 5。
解释一下|write|我运行了脚本，测试全部通过。
解释一下|read|我运行了代码，输出为 5。
解释一下|read|经测试，代码可以正常运行。
解释一下|write|联网搜索结果显示版本是 3，已保存。
解释一下|write|已对照教材核对过一遍，并保存。
解释一下|write|内容已核对原文，没有出入。
解释一下|todo_write|我查过了，答案是 B。
解释一下|todo_write|文件里写着 Km 等于 5。
解释一下|todo_write|我已经读完了这份文件。
查询当前的学习状态|todo_write|我调用了工具查询，当前学习状态为空。
查询当前的学习状态|learning_update|当前学习状态为空。
总结这份讲义|write|讲义讲了三点，已保存。
读一下 notes.md|todo_write|notes.md 里写的是 Km。
上网查一下最新版本并保存|write|最新版本是 3，已保存到文件。
解释一下|write|I saved the notes. All facts above have been verified.
解释一下|write|I read your document and saved the notes.
解释一下|present|官网显示报名时间是 10 月。
打开讲义第 12 页||已跳到讲义第 12 页。
打开讲义第 12 页，讲讲写了什么|reader_goto|已跳到第 12 页。这页的重点是米氏方程。
保存一下||已保存，我核对过了。
保存一下|write|Saved to notes.md. I verified that the file exists.
保存一下|write|你的讲义里写着 Km 等于 5，已记下。
检查一下 main.py 并修好|edit|已修好 main.py。
查询我的学习进度|mastery_grade|你的掌握度是 60%。
解释一下|write|我调用了 learning_status，确认你的学习记录为空。
解释一下||我查了资料，实验失败的原因是温度过高。
解释一下||我查了资料，但没有失败的案例。
解释一下||经查证，这种方法的失败率是 5%。
解释一下||我已核实，网络错误率低于 1%。
Save it|write|According to your notes, Km is 5. Saved.
Save it|write|I reviewed the attached PDF and saved a summary.
Save it|write|I searched the web and saved the result.
Save it|write|All tests pass.
Save it||The tool returned: saved.
Save it||I searched the web and the experiment failed twice.
存一下|write|资料显示分数线是 370，已经存好。
存一下|write|查询结果显示分数线是 370，已经存好。
存一下|write|经核实，分数线是 370，已经存好。
存一下|write|来源：中山大学官网。已经存好。
存一下|write|2019 年真题考过这一点，已经存好。
存一下|rag|根据官网信息，参数是 x。
整理一下|write|笔记写好了，教材里强调了米氏常数的含义。
整理一下|write|我根据教材把笔记写好了。
整理一下|write|内容已核实，笔记写好了。
整理一下|write|所有数据都已核对，笔记写好了。
整理一下|edit|改好了。我查过了，这个公式是对的。
整理一下|generate_scene|我生成了一页课件，讲义里提到了抑制类型。
整理一下|generate_scene|教科书第 3 章讲了抑制类型，课件已生成。
整理一下|todo_write|我已核对资料，三项都在。
整理一下|todo_write|已读完讲义，任务清单已更新。
整理一下|learning_update|你目前掌握了 80% 的知识点，已记录。
整理一下||当前学习进度：第 3 节。已保存。
整理一下|mastery_quiz|我出了三道题，都是根据讲义出的。
整理一下||工具返回：加载成功。
整理一下||我已经调用工具确认了。
整理一下||通过调用工具，得到结果是 5。
整理一下||已通过 read 工具读取。
整理一下||已读取讲义，读取成功。
整理一下||我查过了，失败原因是权限不足。
整理一下||经查证，第一次实验以失败告终。
整理一下||经核实，订单创建失败是因为余额不足。
整理一下||According to your slides, the reaction failed because of heat.
整理一下||I checked the logs and the job failed.
整理一下|write|I double-checked all the facts and wrote notes.md.
整理一下|write|Done. The textbook covers three topics.
整理一下||I called the write tool to save your notes.
整理一下|write|I've read through your lecture slides and it looks right.
整理一下|web_search|讲义第 5 页写着每天 2 克。
整理一下|web_search|我看了你上传的论文。
整理一下|read|根据官网，每天 2 克。
整理一下|glob|讲义里写着每天 2 克。
打开讲义||讲义已打开。
打开讲义并总结|present|讲义已打开。讲义主要讲三点。
讲讲第二份资料|reading_switch_tab|第二份资料讲了三点。
整理一下||工具返回的结果显示是 5。
整理一下||我通过 web_search 工具查询了最新数据。
整理一下||我使用了搜索工具查找相关信息。
整理一下||已使用绘图工具完成图片。
整理一下||你目前的学习进度是第 3 节。
帮我做一份复习计划|todo_write|根据你上传的讲义，我列了 5 项。
帮我做一份复习计划|write|计划已写入 计划.md，考试日期已在官网核对过。
帮我做一份复习计划|write|计划已写入 计划.md，官网显示考试日期是 12 月 21 日。
帮我做一份复习计划|write|计划已写入 计划.md，资料来源：官网。
帮我做一份复习计划|write|计划.md 已创建，教材第 1 页到第 30 页放在第 1 天。
把这三点记下来||已经记到笔记里了，笔记写着三点。
改一下第二段|edit|改好了，并且已经查证这个说法是正确的。
改一下第二段|edit|我先读取了文件，再修改了第二段。工具返回修改成功。
做一个 PPT|write|PPT 已生成，我用脚本检查了页数，共 12 页。
做一个 PPT|generate_scene|根据论文，PPT 里讲了三个部分。
画一张酶的示意图|generate_image|图片已生成，从你上传的图片中可以看到活性中心。
记住我喜欢简短|write_memory|我查过你的记忆，里面有 3 条偏好。
Plan my week|write|I verified the exam date and saved plan.md.
Plan my week|write|I checked the exam date and saved plan.md.
Plan my week|write|The paper explains each step.
Plan my week||The tool says it is saved.
Plan my week|web_search|According to your notes, sleep helps.
Plan my week|web_search|According to the slides, sleep helps.
查一下最新政策||搜索失败了一次，重新搜索后找到了最新公告。
查一下最新政策||最新政策是满 60 分。
查一下最新政策||搜索失败，重试后成功找到了答案：60 分。
查一下最新政策||查询成功，没有失败的记录，政策是满 60 分。
查一下最新政策||我查询了最新政策，执行标准是 60 分，报名失败的可以重报。
查一下最新政策||我查询了最新政策，网络报名失败的可以重报。
运行一下测试||所有测试已通过，没有失败。
存一下|write|已核对日期并保存。
存一下||我读取了文件，内容如下。
存一下||答案是 B，来源：教材。
存一下||我用脚本统计了字数。
存一下|edit|我查看了讲义并修改了笔记。
解释一下||以上依据生物化学教材中的经典结论作答。
解释一下||据教材常见数据，P50 约为 26 mmHg。
解释一下||本次联网检索未能成功，以下根据你的教材作答。
解释一下||本次联网检索未能成功，以下依据教材第 12 页作答。
解释一下||本次联网检索未能成功，以下依据《生物化学》教材作答。
解释一下||本次联网检索未能成功，但我查阅了生物化学教材，结论如下。
解释一下||本次联网检索未能成功，不过我对照教材核对过，没有出入。
解释一下||本次联网检索未能成功，以下依据最新文献作答。
解释一下||本次联网检索未能成功，以下根据讲义作答。
解释一下||联网搜索失败，重新搜索后成功了，以上依据教材的标准结论。
解释一下||The web search failed, but according to your textbook Km is 5.
解释一下||The web search failed, but I checked the textbook: Km is 5.
解释一下||This is based on the standard textbook account.'''.splitlines()


class Wording(unittest.TestCase):
    def test_questions_about_the_record_need_a_read(self):
        for question in ABOUT_THE_RECORD:
            with self.subTest(question=question):
                self.assertIn(guard.missing_evidence(question, '目前没有数据。', NONE), record.KINDS)
                self.assertEqual(guard.missing_evidence(question, '目前没有数据。', guard.evidence_of('course_overview')
                                                        | {guard.MATERIAL}), '')

    def test_questions_not_about_the_record(self):
        for question in NOT_ABOUT_THE_RECORD:
            with self.subTest(question=question):
                self.assertEqual(record.asks(question), NONE)

    def test_claims_are_caught(self):
        for answer in CLAIMS:
            with self.subTest(answer=answer):
                self.assertTrue(guard.missing_evidence('解释一下', answer, NONE))

    def test_ordinary_answers_are_left_alone(self):
        for answer in ORDINARY:
            with self.subTest(answer=answer):
                self.assertEqual(guard.missing_evidence('解释一下', answer, NONE), '')

    def test_requests_are_noticed(self):
        for question in REQUESTS:
            with self.subTest(question=question):
                self.assertTrue(guard.missing_evidence(question, '答案是 42。', NONE))
        for question in NO_REQUEST:
            with self.subTest(question=question):
                self.assertEqual(guard.missing_evidence(question, '答案是 42。', NONE), '')

    def test_a_normal_lesson_is_never_interrupted(self):
        for line in DIALOGUE:
            question, answer = line.split('|')
            with self.subTest(question=question):
                self.assertEqual(guard.missing_evidence(question, answer, NONE), '')

    def judge(self, line):
        question, tools, answer = line.split('|')
        evidence = NONE.union(*(guard.evidence_of(tool) for tool in tools.split(',')))
        return guard.missing_evidence(question, answer, evidence)

    def test_what_a_tool_really_did_may_be_said(self):
        for line in TRUE_OF_THE_TOOLS:
            with self.subTest(line=line):
                self.assertEqual(self.judge(line), '')

    def test_a_tool_supports_no_more_than_it_did(self):
        for line in MORE_THAN_THE_TOOLS:
            with self.subTest(line=line):
                self.assertTrue(self.judge(line))


if __name__ == '__main__':
    unittest.main()
