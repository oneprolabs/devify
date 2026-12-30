// @vitest-environment happy-dom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import DetailInfoCard from './DetailInfoCard.vue'
import en from '@/locales/en.json'
import zh from '@/locales/zh-CN.json'

const render = (locale, source) =>
  mount(DetailInfoCard, {
    props: {
      threadline: {
        source,
        sender: 'wechat-share@import.invalid',
        received_at: '2026-12-30'
      },
      formatDate: (value) => value,
      saving: () => false
    },
    global: {
      plugins: [
        createI18n({ legacy: false, locale, messages: { en, 'zh-CN': zh } })
      ]
    }
  })

describe('DetailInfoCard source provenance', () => {
  it.each([
    ['zh-CN', '来源', '微信分享', '原始发送人', '未知', '导入时间'],
    [
      'en',
      'Source',
      'WeChat share',
      'Original sender',
      'Unknown',
      'Imported at'
    ]
  ])(
    'shows verified WeChat origin and unknown sender in %s',
    (locale, ...labels) => {
      const wrapper = render(locale, 'wechat_share')
      labels.forEach((label) => expect(wrapper.text()).toContain(label))
      expect(wrapper.text()).toContain('2026-12-30')
      expect(wrapper.text()).not.toContain('wechat-share@import.invalid')
      wrapper.unmount()
    }
  )

  it.each([
    ['zh-CN', '发件人', '接收'],
    ['en', 'From', 'Received']
  ])(
    'preserves ordinary and legacy email fields in %s',
    (locale, from, received) => {
      for (const source of ['email', undefined]) {
        const wrapper = render(locale, source)
        expect(wrapper.text()).toContain(from)
        expect(wrapper.text()).toContain(received)
        expect(wrapper.text()).toContain('wechat-share@import.invalid')
        wrapper.unmount()
      }
    }
  )
})
