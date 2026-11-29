---
layout: page
---

<script setup>
import Hero from '../.vitepress/theme/components/Hero.vue'
import Features from '../.vitepress/theme/components/Features.vue'
import HowItWorks from '../.vitepress/theme/components/HowItWorks.vue'
import UseCases from '../.vitepress/theme/components/UseCases.vue'
import OpenSourceBanner from '../.vitepress/theme/components/OpenSourceBanner.vue'
import Pricing from '../.vitepress/theme/components/Pricing.vue'
import ContactSection from '../.vitepress/theme/components/ContactSection.vue'
import Footer from '../.vitepress/theme/components/Footer.vue'

const heroData = {
  badge: '网页版邮件转发 · 桌面客户端内测',
  githubUrl: 'https://github.com/cloud2ai/devify',
  title: 'AI Ready 的个人聊天记录<br>让 Agent 用上你的上下文',
  subtitle: '网页版通过邮件整理你选中的聊天记录。桌面内测版在你的设备上读取记录，由你决定是否备份、是否让个人 Agent 使用。',
  points: [
    { icon: 'unified', text: '通过邮件转发选中的记录' },
    { icon: 'search', text: '随时检索已备份的记录' },
    { icon: 'ai', text: '让 Agent 读取获准的资料' },
    { icon: 'process', text: '接入你已在用的 Agent 平台' }
  ],
  primaryButtonText: '免费使用网页版',
  primaryButtonLink: 'https://app.aimychats.com/register',
  secondaryButtonText: '查看功能介绍',
  secondaryButtonLink: '/zh/#features',
  carouselSlides: [
    {
      image: '/images/console/forwarded-chats-zh.webp',
      alt: 'AImyChats 网页版的邮件会话列表、AI 摘要和待办（示例数据）',
      title: '网页版 · 邮件转发与 AI 分析',
      description: '将选中的聊天、邮件或截图发到专属邮箱，在控制台查看 AI 摘要、待办和原文。'
    },
    {
      image: '/images/desktop/whatsapp-chats-zh.webp',
      alt: 'AImyChats 桌面内测版的会话列表和消息（示例数据）',
      title: '桌面内测 · 本地查阅聊天',
      description: '读取你设备上已有的聊天记录，按关键词查找消息并回看上下文。'
    },
    {
      image: '/images/desktop/whatsapp-backup-zh.webp',
      alt: 'AImyChats 桌面客户端的备份周期设置',
      title: '桌面内测 · 按需备份',
      description: '由你选择是否上传、备份哪些会话以及何时备份，让重要记录日后仍可查阅。'
    },
    {
      image: '/images/desktop/agent-skills-zh.webp',
      alt: 'AImyChats 桌面客户端的 Agent Skills 安装入口',
      title: '桌面内测 · 接入个人 Agent',
      description: '通过 AImyChats Skill 让 Codex CLI、Claude Code、OpenCode 或 WorkBuddy 读取授权内容。'
    }
  ],
  features: []
}

const emailForwardingData = {
  title: '网页版 · 三步处理转发的聊天记录',
  subtitle: '使用聊天应用自带的选择和分享功能，按需转发聊天、邮件或截图。',
  steps: [
    {
      icon: 'dashboard',
      title: '选中要处理的内容',
      description: '在原应用选择你要保存或整理的消息、邮件和图片。'
    },
    {
      icon: 'email',
      title: '转发到你的专属邮箱',
      description: '通过邮件发送选中的内容。收件地址可在网页版账户设置中找到。'
    },
    {
      icon: 'ai',
      title: '在网页版查看结果',
      description: '服务端分析转发的图文，生成摘要、标签和待办。你可以搜索记录并查看原文和附件。'
    }
  ]
}

const howItWorksData = {
  title: '桌面客户端（内测中）',
  subtitle: '直接读取本机聊天工具中的记录，自动按会话整理。是否上传备份、是否授权 Agent 在本机读取，由你分别决定。',
  steps: [
    {
      icon: 'dashboard',
      title: '连接聊天工具，查阅本地记录',
      description: '连接客户端支持的聊天工具，例如 WhatsApp，即可搜索和查看本机已有的聊天。仅查阅时无需上传记录。',
      screenshot: {
        src: '/images/desktop/whatsapp-chats-zh.webp',
        alt: '客户端按会话展示本地聊天记录（WhatsApp 示例）',
        width: 1320,
        height: 530
      }
    },
    {
      icon: 'email',
      title: '选择是否上传备份',
      description: '启用备份后，选定的会话和历史范围会按你设置的周期上传到配置的服务端。',
      screenshot: {
        src: '/images/desktop/whatsapp-backup-zh.webp',
        alt: '客户端设置备份方式和周期的页面',
        width: 1320,
        height: 530
      }
    },
    {
      icon: 'integration',
      title: '按需授权 Agent 读取',
      description: '有权限的内测账号可安装 AImyChats Skill，让 Agent 在本机读取授权记录。Agent 调用模型时，内容的处理位置取决于你使用的模型和配置。',
      screenshot: {
        src: '/images/desktop/agent-skills-zh.webp',
        alt: '客户端为支持的 Agent 安装 AImyChats Skill 的页面',
        width: 1320,
        height: 530
      }
    }
  ]
}

const featuresData = {
  title: '整理、留存和使用你的聊天记录',
  subtitle: '网页版处理你主动转发的内容，桌面内测版提供本地查阅、备份和 Agent Skills。',
  features: [
    {
      icon: 'ai',
      title: '网页版 · 邮件转发与图文分析',
      description: '把文字和图片转发到专属邮箱，查看 AI 摘要、标签和待办。启用「发票管家」后，还能识别邮件发票，按报销组整理。'
    },
    {
      icon: 'search',
      title: '网页版 · 搜索归档',
      description: '按关键词查找转发过的会话，在控制台核对原文和附件。'
    },
    {
      icon: 'backup',
      title: '桌面内测 · 本地查阅与备份',
      description: '在本机查找聊天。希望长期留存时，可自行选择会话、备份范围和周期。'
    },
    {
      icon: 'integration',
      title: '桌面内测 · Agent Skills',
      description: '在你常用的 Agent 中使用获准的聊天、待办和报告，整理进展或找出需要跟进的承诺。'
    }
  ]
}

const useCasesData = {
  title: '你的个人 Agent 可以用聊天做什么？',
  subtitle: '从你授权的聊天记录开始，整理下一步、核对沟通细节。',
  useCases: [
    {
      icon: 'sales',
      role: '销售 / 客户经理',
      subtitle: '跟进客户答应过的事',
      description: '拜访前，把客户会话交给你常用的 Agent，核对需求、承诺和下次要确认的事项。',
      benefits: [
        '备份重要客户会话',
        '找回需求变更的原文',
        '梳理承诺和期限',
        '整理下次跟进清单'
      ]
    },
    {
      icon: 'team',
      role: '项目经理',
      subtitle: '从项目群提取下一步',
      description: '让 Agent 阅读获准的项目讨论，整理本周决定、负责人和待确认事项。',
      benefits: [
        '汇总讨论结果',
        '查看决定的原文',
        '找出未处理的事项',
        '为项目同步做准备'
      ]
    },
    {
      icon: 'lawyer',
      role: '律师 / 顾问',
      subtitle: '按时间核对沟通经过',
      description: '备份需要留存的会话。复盘时让 Agent 按时间梳理讨论，再回到原消息核对细节。',
      benefits: [
        '备份选定会话',
        '定位关键沟通节点',
        '整理时间线',
        '核对原文和日期'
      ]
    },
    {
      icon: 'team',
      role: '企业高管',
      subtitle: '准备会前资料与进度回顾',
      description: '让自己的 Agent 结合获准的会话、待办和已有报告，整理近期进展与需要决策的问题。',
      benefits: [
        '读取已有报告',
        '梳理决定和进度',
        '识别需要关注的问题',
        '保留原文依据'
      ]
    },
    {
      icon: 'doctor',
      role: '医生 / 咨询师',
      subtitle: '回顾获准留存的沟通',
      description: '在你选择的会话范围内查阅历史记录，核对已确认的沟通和后续安排。',
      benefits: [
        '选择要留存的会话',
        '定位原始消息',
        '梳理沟通时间线',
        '查看需跟进的安排'
      ]
    },
    {
      icon: 'finance',
      role: '金融顾问',
      subtitle: '核对客户问过什么',
      description: '从已备份的会话找回客户提问、沟通结论与待回应的问题。',
      benefits: [
        '复查客户的原始提问',
        '找回沟通结论',
        '整理待回复事项',
        '按关键词找历史消息'
      ]
    }
  ]
}

const pricingData = {
  title: '网页版价格',
  subtitle: '以下套餐适用于现有的邮件转发、归档和 AI 分析服务。桌面备份和 Agent Skills 仍在内测，正式开放时间与价格待公布。',
  featuredLabel: '最受欢迎',
  plans: [
    {
      name: '免费体验',
      description: ' ',
      price: '$0',
      period: '/ 月',
      buttonText: '免费开始',
      buttonLink: 'https://app.aimychats.com/register',
      features: [
        '每月 5 组对话',
        '每组最多 5 个附件',
        '存储空间 1 GB',
        '数据保留 30 天',
        'AI 图片识别',
        'AI 智能摘要',
        '基础智能分析',
        '基础搜索'
      ],
      additionalInfo: '适合个人试用，完整体验核心功能，零门槛上手。'
    },
    {
      name: 'Starter',
      description: '个人用户',
      price: '$4.99',
      period: '/ 月',
      buttonText: '立即订阅',
      buttonLink: 'https://app.aimychats.com/register',
      features: [
        '每月 100 组对话',
        '每组最多 10 个附件',
        '存储空间 5 GB',
        '数据保留 1 年',
        'AI 图片识别',
        'AI 智能摘要',
        '多场景智能分析',
        '高级搜索',
        '元数据自动分析',
        '非图片附件保存与下载',
        '中英西三语智能分析'
      ],
      additionalInfo: '适合个人日常转发、查找和整理聊天记录。'
    },
    {
      name: 'Standard',
      description: '专业用户',
      price: '$9.90',
      period: '/ 月',
      buttonText: '立即订阅',
      buttonLink: 'https://app.aimychats.com/register',
      featured: true,
      features: [
        '每月 500 组对话',
        '每组最多 15 个附件',
        '存储空间 10 GB',
        '数据保留 3 年',
        'AI 图片识别',
        'AI 智能摘要',
        '多场景智能分析',
        '高级搜索',
        '元数据自动分析',
        '非图片附件保存与下载',
        '中英西三语智能分析',
        'IMAP 邮件自动收取（即将开放）',
        '智能摘要对接 JIRA（即将开放）'
      ],
      additionalInfo: '适合专业人士和小团队，大量沟通记录长期存档。'
    },
    {
      name: 'Pro',
      description: '企业用户',
      price: '$29.99',
      period: '/ 月',
      buttonText: '立即订阅',
      buttonLink: 'https://app.aimychats.com/register',
      features: [
        '每月 2000 组对话',
        '每组最多 25 个附件',
        '存储空间 20 GB',
        '数据永久保存',
        'AI 图片识别',
        'AI 智能摘要',
        '多场景智能分析',
        '高级搜索',
        '元数据自动分析',
        '非图片附件保存与下载',
        '中英西三语智能分析',
        'IMAP 邮件自动收取（即将开放）',
        '智能摘要对接 JIRA（即将开放）'
      ],
      additionalInfo: '适合企业级数据量，图文结合分析，所有沟通记录永久留存。'
    }
  ],
  note: '所有付费方案均可随时升降级，按月计费，随时取消，无任何违约金。',
  contactCta: {
    title: '需要私有化部署？',
    description: '数据合规、定制规模，或完全私有的运行环境——欢迎聊聊你的需求。',
    buttonText: '联系我们',
    mailto: { user: 'opensource', domain: 'oneprocloud.com', subject: '私有化部署咨询' }
  }
}

const contactData = {
  title: '联系我们',
  subtitle: '两个邮箱，两种用途——找到对的那个。',
  ctaLabel: '发送邮件',
  items: [
    {
      icon: 'deploy',
      title: '开源部署咨询',
      description: '打算自己部署 Devify？我们可以帮你规划方案。',
      user: 'opensource',
      domain: 'oneprocloud.com',
      subject: '开源部署咨询'
    },
    {
      icon: 'support',
      title: '技术支持',
      description: '账户或产品使用中遇到问题？联系我们的支持团队。',
      user: 'support',
      domain: 'oneprocloud.com',
      subject: '技术支持请求'
    }
  ]
}

const footerData = {
  companyName: 'AImyChats',
  companyDescription: '通过邮件整理记录，按需备份聊天，让个人 Agent 用上你授权的上下文。',
  copyright: '',
  productTitle: '产品',
  resourceTitle: '资源',
  companyTitle: '联系我们',
  aboutTitle: '关于',
  socialLinks: [
    { icon: 'github', url: 'https://github.com/cloud2ai/devify', name: 'GitHub' }
  ],
  productLinks: [
    { text: '功能特性', url: '/zh/#features' },
    { text: '价格方案', url: '/zh/#pricing' }
  ],
  resourceLinks: [
    { text: '常见问题', url: '/zh/faq.html' },
    { text: '使用帮助', url: '/zh/guide/console.html' }
  ],
  companyLinks: [
    { text: '开源部署咨询', mailto: { user: 'opensource', domain: 'oneprocloud.com' } },
    { text: '技术支持', mailto: { user: 'support', domain: 'oneprocloud.com' } }
  ],
  aboutLinks: [
    { text: '关于我们', url: '/zh/#about' }
  ],
  legalLinks: [
    { text: '隐私政策', url: '/zh/privacy.html' },
    { text: '服务条款', url: '/zh/terms.html' }
  ]
}
</script>

<Hero v-bind="heroData" />
<Features v-bind="featuresData" />
<HowItWorks id="email-forwarding" class="!bg-white" v-bind="emailForwardingData" />
<HowItWorks id="desktop-beta" v-bind="howItWorksData" />
<UseCases v-bind="useCasesData" />
<Pricing v-bind="pricingData" />
<OpenSourceBanner
  id="about"
  github-url="https://github.com/cloud2ai/devify"
  badge-text="完全开源"
  heading-line1="AImyChats 背后的引擎"
  heading-line2="Devify 已在 GitHub 开源"
  description="Devify 负责保存和分析你上传的聊天记录。你可以在 GitHub 查阅代码、自行部署或参与开发。"
  model-note="不受任何模型厂商锁定——从主流商业模型到 DeepSeek、通义千问等开源模型，均可自由选择、随时切换。"
  example-prompt="用 AImyChats Skill 回顾这周的项目讨论，列出大家定了什么、我答应了什么，并附上相关原文。"
  view-repo-text="查看 GitHub 仓库"
  star-text="给项目 Star"
/>
<ContactSection v-bind="contactData" />
<Footer v-bind="footerData" />
