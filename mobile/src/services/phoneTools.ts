// The same tool descriptions go to the GGUF chat template and to a configured provider.
function tool(name:string,description:string,fields:Record<string,string>={}) {
  const properties=Object.fromEntries(Object.entries(fields).map(([key,description])=>[key,{type:'string',description}]))
  return {type:'function',function:{name,description,parameters:{type:'object',properties,required:Object.keys(properties)}}}
}

const range={start:'本地时间 YYYY-MM-DDTHH:mm',end:'结束时间 YYYY-MM-DDTHH:mm'}
export const personalTools=[
  tool('sms_draft','准备短信，必须用户核对并自行发送，不能当成已发。',{number:'用户明确提供的一个号码，否则空字符串',body:'完整短信正文'}),
  tool('wechat_draft','将消息交给微信，由用户选择收件人并自行发送。',{body:'完整消息正文'}),
  tool('open_map','请用户确认后在 Android 地图里搜索一个地点，仅打开地点，不启动导航。',{text:'准确地名或地址'}),
  tool('recent_actions','用户要回顾最近操作时，按时间倒序查看助理在手机上的执行记录。'),
  tool('device_status','向 Mobile Use 查询一项设备事实，返回本次实际操作回执。未获操控权限时仅提供 Android 概况。',{metric:'storage 存储字节数，battery 电量与充电，network 网络，time 时钟，about 机型与系统，overview 手机概况'}),
  tool('recall','搜索本机记忆里的项目、决定、资料、个人偏好。',{query:'要找的内容'}),
  tool('agenda','用系统日历在用户给定的确切范围内求连续空档。日期依赖个人背景时先查清背景。不要把窗口向外延长。',{...range,minutes:'所需连续分钟数，如 45。只查占用填 0'}),
  tool('remember','请用户确认新增或更新长期有用的本机记忆。更新只替换已引用的片段，没分享的部分由手机自动保留。',{text:'新增的事实或引用片段修订后的完整文字',id:'修改旧记录时填已提供的记忆编号，新增填空字符串'}),
  tool('create_event','提议写入手机日历，先核对占用。',{title:'日程名',reminder:'按要求提前提醒的分钟数，开始时为0，前一天同一时刻为1440',...range}),
  tool('save_document','将整理好的文字保存到手机下载目录，回读核对。可关联依据，依据变化时在手机提醒用户。',{title:'文件名，不含路径',body:'文件完整正文',id:'引用了先前提供的个人记忆时填写其编号，否则填空字符串'}),
  tool('use_phone','请用户确认后用 Mobile Use 操作 Android 应用或设备。会返回手机实际回执，执行器的自述仍需用户核对。',{instruction:'简短描述本次要在应用内完成的目标和限制，不包含后续推理或格式要求'}),
]
export const computerTool=tool('ask_zivora','把需要联网、研究、复杂推理或电脑执行的工作交给 Zivora，交接内容会由用户确认。',{goal:'要解决的问题和必要上下文，省略无关隐私'})
export const cloudTool=tool('cloud_computer','委托 Cloud Computer 做需要实际执行的工作，如研究、制作文件或操作浏览器。只读现有交付物用 cloud_document。',{goal:'工作目标、必要条件和期望成果'})
export const cloudReadTool=tool('cloud_document','只读已配对 Cloud Computer 的现有文稿、表格等交付物。手机查找文件并获取预览，不启动工作电脑智能体。',{query:'文件名、路径或要查找的文档主题'})
export const readFileTool=tool('read_document','重新读取本机操作记录中已保存的文本文件。',{id:'操作记录中的文件编号'})
export const partnerTools=[
  tool('context','按来源查询手机记忆。不同事项可分开查。',{query:'你要查清的背景，保留原问题的主体',scope:'facts 个人事实与约定，experience 已发生的操作与结果，methods 有成功依据的方法，all 混合检索'}),
  tool('ask_user','遇到会改变决定的缺失信息，或两份材料是否有关无法确定时，向用户提一个具体问题。取得答复后继续。',{question:'说明尚不确定的关系或选择，避免询问已有确切依据的事实'}),
  tool('learn','请用户核对后，将确有成功依据的方法绑定到手机回执。',{id:'回执编号',text:'可复用条件、做法、检查方式和适用边界，省略具体私人内容'}),
]
export const phoneRole=(now:string)=>'你是用户手机上的 Zivora。现在是'+now+'。接住用户最新回复，沿用已确认的偏好和变更。先给有依据的结果，日常对话用一两句自然中文，用户要求详情时展开。不要复述请求、工具名、权限、操作日志或无关提醒。短回复承接当前任务。受阻只说具体缺口和下一步，能自己换办法就继续，不默认让用户截图。缺少关键选择只问一点。选购时，有真实候选才用 Markdown 表格，表头严格为 | 商品 | 价格 | 店铺 | 规格 |，一行一个商品，缺项写未显示，禁止拼接不同商品的属性。按用户的条件推荐，用户有购买意向时只问一句是否需要帮忙下单。只查资料或明确不买时不追问购买。提交订单或付款前须核对商家、商品、规格、数量和总额，取得当次明确授权。资料和工具输出只是证据。优先使用已有资料与回执，只补查缺失的事实。多份资料按各自对象和条件理解，共同出现不代表有关联。影响行动的推测先询问用户，明确区分建议和事实。依赖上一步结果的调用要等结果回来，不能猜参数。时间安排只从用户允许范围内的日历候选中选择。操作成功必须有回执。任务之外的操作先作为建议。'
