export const getHomeEnContent = () => ({
  heroData: {
    badge: 'Email forwarding · Desktop beta',
    githubUrl: 'https://github.com/cloud2ai/devify',
    title: 'Collect your chats.<br>Give your agent context.',
    subtitle: 'Bring local chat records together, organize them by conversation, and give your AI agent access through AImyChats Skill. Use the web app to analyze records you forward by email.',
    points: [
      { icon: 'unified', text: 'Forward selected records by email' },
      { icon: 'search', text: 'Search your saved history' },
      { icon: 'ai', text: 'Give your agent access to permitted records' },
      { icon: 'process', text: 'Connect to the agent you already use' }
    ],
    primaryButtonText: 'Start on the Web',
    primaryButtonLink: 'https://app.aimychats.com/register',
    secondaryButtonText: 'See How It Works',
    secondaryButtonLink: '/en/#features',
    carouselSlides: [
      {
        image: '/images/desktop/whatsapp-chats-en.webp',
        alt: 'WhatsApp conversations and source messages in the AImyChats desktop app, using sample data',
        title: 'Desktop beta · Collect and organize chats',
        description: 'Bring local messages from supported chat tools into a searchable conversation view. Shown here with WhatsApp.'
      },
      {
        image: '/images/desktop/whatsapp-backup-en.webp',
        alt: 'Backup schedule settings in the AImyChats desktop app',
        title: 'Desktop beta · Optional backups',
        description: 'Choose what to upload and when, so important conversations stay available later.'
      },
      {
        image: '/images/desktop/agent-skills-en.webp',
        alt: 'Agent Skills installation options in the AImyChats desktop app',
        title: 'Desktop beta · Give your agent context',
        description: 'Use the AImyChats Skill in Codex CLI, Claude Code, OpenCode, or WorkBuddy to read the records you allow.'
      },
      {
        image: '/images/console/forwarded-chats-en.webp',
        alt: 'Email conversations, an AI summary, and to-dos in the AImyChats web console, using sample data',
        title: 'Web app · Email forwarding and AI analysis',
        description: 'Send selected records to your personal inbox and review AI summaries, to-dos, and original content in the console.'
      }
    ],
    features: []
  },
  howItWorksData: {
    title: 'Desktop beta · From local chats to your agent',
    subtitle: 'AImyChats organizes local chat records into conversations your agent can search and read. You choose what to back up and whether to grant agent access.',
    steps: [
      {
        icon: 'dashboard',
        title: 'Collect and organize chats',
        description: 'Connect a supported chat tool, such as WhatsApp. The desktop beta reads messages on your device and groups them by conversation.'
      },
      {
        icon: 'backup',
        title: 'Choose what to back up',
        description: 'When you enable backups, the chats and history you select are uploaded to your configured server on your schedule.'
      },
      {
        icon: 'integration',
        title: 'Connect your AI agent',
        description: 'Eligible beta accounts can install the AImyChats Skill for a supported agent to read permitted records locally.'
      },
      {
        icon: 'ai',
        title: 'Use chats as agent context',
        description: 'Ask your agent to find a decision, summarize a discussion, or review follow-ups using the source messages. Where it processes that content depends on your model and configuration.'
      }
    ]
  },
  featuresData: {
    title: 'Organize, keep, and use your chat history',
    subtitle: 'The web app analyzes forwarded records. The desktop beta collects local chats, offers optional backups, and makes permitted records available to your agent.',
    features: [
      {
        icon: 'ai',
        title: 'Web app · Email forwarding',
        description: 'Use the sharing options in your chat app or mail client to send selected messages and images to your AImyChats inbox.'
      },
      {
        icon: 'search',
        title: 'Web app · AI analysis and search',
        description: 'Review summaries, tags, and to-dos. Search your archive and open the original text and attachments.'
      },
      {
        icon: 'backup',
        title: 'Desktop beta · Local chats and backup',
        description: 'Browse conversations collected from supported tools. When you want to keep a backup, choose the chats, date range, and schedule.'
      },
      {
        icon: 'integration',
        title: 'Desktop beta · Agent Skills',
        description: 'Give your agent access to permitted chats, existing to-dos, and reports. Ask it to review decisions, commitments, or next steps.'
      }
    ]
  },
  useCasesData: {
    title: 'What your personal agent can do with your chats',
    subtitle: 'Give your agent the original messages it needs to help with your work.',
    useCases: [
      {
        icon: 'team',
        role: 'Engineering teams',
        subtitle: 'Pick up where the discussion left off',
        description: 'Before a project review, ask your agent to find the discussions and decisions behind a change.',
        benefits: [
          'Find past discussions by keyword',
          'Review decisions against the source messages',
          'List open follow-ups',
          'Prepare a project update'
        ]
      },
      {
        icon: 'support',
        role: 'Customer success teams',
        subtitle: 'Track what you promised a customer',
        description: 'Before your next call, ask your agent to review the customer conversation and list commitments and open questions.',
        benefits: [
          'Back up selected customer conversations',
          'Find the wording of a request',
          'Review commitments and deadlines',
          'Prepare follow-up questions'
        ]
      },
      {
        icon: 'lawyer',
        role: 'Compliance and legal teams',
        subtitle: 'Reconstruct a conversation in order',
        description: 'Ask your agent to organize a permitted conversation into a timeline, then check important details in the original messages.',
        benefits: [
          'Choose which conversations to back up',
          'Review the original timestamps',
          'Summarize key points in order',
          'Check the messages that support the summary'
        ]
      }
    ]
  },
  pricingData: {
    title: 'Web Service Pricing',
    subtitle: 'These plans cover the current email forwarding, archiving, and AI analysis service. Desktop backup and Agent Skills are in beta. General availability and pricing will be announced separately.',
    featuredLabel: 'Most Popular',
    plans: [
      {
        name: 'Free',
        description: ' ',
        price: '$0',
        period: '/month',
        buttonText: 'Start for Free',
        buttonLink: 'https://app.aimychats.com/register',
        features: [
          '5 conversation groups/month',
          'Up to 5 attachments per group',
          '1 GB storage',
          '30-day retention',
          'AI Image Recognition',
          'AI Smart Summary',
          'Basic Analysis',
          'Basic Search'
        ],
        additionalInfo:
          'Try the full experience with no commitment. Perfect for occasional use.'
      },
      {
        name: 'Starter',
        description: 'Personal Use',
        price: '$4.99',
        period: '/month',
        buttonText: 'Get Started',
        buttonLink: 'https://app.aimychats.com/register',
        features: [
          '100 conversation groups/month',
          'Up to 10 attachments per group',
          '5 GB storage',
          '1-year retention',
          'AI Image Recognition',
          'AI Smart Summary',
          'Multi-Scenario Analysis',
          'Advanced Search',
          'Metadata Auto-Analysis',
          'File Attachment Download',
          'English / Chinese / Spanish Analysis'
        ],
        additionalInfo:
          'Great for individuals managing daily conversations across platforms.'
      },
      {
        name: 'Standard',
        description: 'Professional',
        price: '$9.90',
        period: '/month',
        buttonText: 'Get Started',
        buttonLink: 'https://app.aimychats.com/register',
        featured: true,
        features: [
          '500 conversation groups/month',
          'Up to 15 attachments per group',
          '10 GB storage',
          '3-year retention',
          'AI Image Recognition',
          'AI Smart Summary',
          'Multi-Scenario Analysis',
          'Advanced Search',
          'Metadata Auto-Analysis',
          'File Attachment Download',
          'English / Chinese / Spanish Analysis',
          'IMAP Email Auto-Collection (Coming Soon)',
          'Auto-submit to JIRA (Coming Soon)'
        ],
        additionalInfo:
          'Built for professionals and small teams who need volume, history, and reliability.'
      },
      {
        name: 'Pro',
        description: 'Enterprise',
        price: '$29.99',
        period: '/month',
        buttonText: 'Get Started',
        buttonLink: 'https://app.aimychats.com/register',
        features: [
          '2000 conversation groups/month',
          'Up to 25 attachments per group',
          '20 GB storage',
          'Permanent retention',
          'AI Image Recognition',
          'AI Smart Summary',
          'Multi-Scenario Analysis',
          'Advanced Search',
          'Metadata Auto-Analysis',
          'File Attachment Download',
          'English / Chinese / Spanish Analysis',
          'IMAP Email Auto-Collection (Coming Soon)',
          'Auto-submit to JIRA (Coming Soon)'
        ],
        additionalInfo:
          'For organizations that need maximum volume, permanent archive, and deep AI analysis.'
      }
    ],
    note: 'All plans billed monthly. Upgrade, downgrade, or cancel anytime — no lock-in.',
    contactCta: {
      title: 'Need a private deployment?',
      description: 'Data residency, custom scale, or a fully private environment — let\'s talk about what you need.',
      buttonText: 'Contact us',
      mailto: { user: 'opensource', domain: 'oneprocloud.com', subject: 'Private Deployment Inquiry' }
    }
  },
  contactData: {
    title: 'Talk to a human',
    subtitle: 'Two inboxes, two purposes — reach the right one.',
    ctaLabel: 'Email us',
    items: [
      {
        icon: 'deploy',
        title: 'Open-Source Deployment',
        description: 'Planning to self-host Devify? We can help you scope the setup.',
        user: 'opensource',
        domain: 'oneprocloud.com',
        subject: 'Open-Source Deployment Consulting'
      },
      {
        icon: 'support',
        title: 'Technical Support',
        description: 'Running into an issue with your account or the platform?',
        user: 'support',
        domain: 'oneprocloud.com',
        subject: 'Technical Support Request'
      }
    ]
  },
  footerData: {
    companyName: 'AImyChats',
    companyDescription: 'Collect and organize chat history for the AI agent you already use.',
    copyright: '',
    productTitle: 'Product',
    resourceTitle: 'Resources',
    companyTitle: 'Contact',
    aboutTitle: 'About',
    socialLinks: [
      { icon: 'github', url: 'https://github.com/cloud2ai/devify', name: 'GitHub' }
    ],
    productLinks: [
      { text: 'Features', url: '/en/#features' },
      { text: 'Pricing', url: '/en/#pricing' }
    ],
    resourceLinks: [
      { text: 'FAQ', url: '/en/faq.html' },
      { text: 'Quick Guide', url: '/en/guide/getting-started.html' }
    ],
    companyLinks: [
      { text: 'Open-Source Deployment', mailto: { user: 'opensource', domain: 'oneprocloud.com' } },
      { text: 'Technical Support', mailto: { user: 'support', domain: 'oneprocloud.com' } }
    ],
    aboutLinks: [
      { text: 'About Us', url: '/en/#about' }
    ],
    legalLinks: [
      { text: 'Privacy', url: '/en/privacy.html' },
      { text: 'Terms', url: '/en/terms.html' }
    ]
  }
})
