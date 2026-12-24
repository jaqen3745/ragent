---
title: 前置信息
---

标题一
======

# 带 `代码` 和 [链接](https://example.com "标题") 的标题 #

段落第一行
第二行接着写，中文软换行。English soft
break here.  
硬换行之后。\
反斜杠换行。

空格&nbsp;不换行，全角　空格，<https://example.com/auto>，裸链接 https://example.com/bare，mail@example.com

[引用链接][ref] 和 ![引用图][img]，脚注[^1]，~~删除线~~，***粗斜体***，__下划线粗体__，a_b_c。

[ref]: https://example.com/ref
[img]: https://example.com/img.png "图"

![](https://example.com/no-alt.png)

![独占一行](https://example.com/alone.gif)
![第二张](https://example.com/second.webp)

![图后有字](https://example.com/text.png) 后面的文字

- 一级
  - 二级
    - 三级
- 带段落

  第二段

  ```python
  print("列表里的代码")
  ```
- [ ] 待办
- [x] 完成

3. 从三开始
4. 第四

* 换符号的列表

> 引用第一行
> 引用第二行
>
> - 引用里的列表
>
> > 嵌套引用

紧跟段落的表
| a | b |
|---|---|
| 1 | 2 |

| 单列 |
|---|
| 1 |

a | b
--|--
1 | 2 | 3
4

| 含代码 | 含转义 |
|:--|--:|
| `x|y` | c\|d |

<table><tr><th>名</th><th>值</th></tr><tr><td colspan="1">甲</td><td>1<br>2</td></tr></table>

<div>
<p>HTML 块</p>

</div>

行内 <b>HTML</b> 标签<br>换行 &copy; &#20013; &unknown;

    缩进代码
      保留缩进

~~~yaml title="x"
key: "`值`"
~~~

```
没有结束的代码块
