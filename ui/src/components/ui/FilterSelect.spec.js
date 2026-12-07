// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import FilterSelect from './FilterSelect.vue'

describe('FilterSelect', () => {
  let wrapper

  afterEach(() => {
    wrapper?.unmount()
    document.body
      .querySelectorAll('[data-filter-select-menu]')
      .forEach((menu) => menu.remove())
  })

  it('teleports the open menu outside clipping ancestors and selects an option', async () => {
    wrapper = mount(FilterSelect, {
      attachTo: document.body,
      props: {
        label: '状态：全部',
        options: [
          { value: null, label: '全部' },
          { value: false, label: '未完成' },
          { value: true, label: '已完成' }
        ],
        modelValue: null,
        size: 'sm'
      }
    })

    await wrapper.get('button').trigger('click')

    const menu = document.body.querySelector('[data-filter-select-menu]')
    expect(menu).not.toBeNull()
    expect(menu.parentElement).toBe(document.body)
    expect(menu.querySelectorAll('button')).toHaveLength(3)

    menu.querySelectorAll('button')[1].click()
    await flushPromises()

    expect(wrapper.emitted('update:modelValue')).toEqual([[false]])
    expect(document.body.querySelector('[data-filter-select-menu]')).toBeNull()
  })
  it('matches the trigger width in compact mode', async () => {
    wrapper = mount(FilterSelect, {
      props: {
        label: '30 天',
        options: [{ value: 0, label: '永不过期' }],
        matchTriggerWidth: true
      }
    })
    const trigger = wrapper.get('button')
    vi.spyOn(trigger.element, 'getBoundingClientRect').mockReturnValue({
      bottom: 60,
      right: 200,
      width: 86
    })
    expect(trigger.get('[aria-hidden="true"][data-option-width]').text()).toBe(
      '永不过期'
    )
    await trigger.trigger('click')
    const menu = document.body.querySelector('[data-filter-select-menu]')
    expect(menu.style.width).toBe('86px')
    expect(menu.classList.contains('min-w-[150px]')).toBe(false)
  })

  it('moves keyboard focus and closes when disabled', async () => {
    wrapper = mount(FilterSelect, {
      attachTo: document.body,
      props: {
        label: '30 天',
        modelValue: 30,
        options: [
          { value: 30, label: '30 天' },
          { value: 0, label: '永不过期' }
        ]
      }
    })

    const trigger = wrapper.get('button')
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    await flushPromises()
    expect(document.activeElement.textContent.trim()).toBe('30 天')
    document.activeElement.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true })
    )
    expect(document.activeElement.textContent.trim()).toBe('永不过期')
    document.activeElement.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })
    )
    await flushPromises()
    expect(document.activeElement).toBe(trigger.element)
    expect(trigger.attributes('aria-expanded')).toBe('false')

    await trigger.trigger('click')
    await wrapper.setProps({ disabled: true })
    expect(document.body.querySelector('[data-filter-select-menu]')).toBeNull()
    expect(trigger.element.disabled).toBe(true)
  })
})
