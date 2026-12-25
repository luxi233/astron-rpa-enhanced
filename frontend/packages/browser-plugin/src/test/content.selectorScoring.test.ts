/** @format */

import { describe, expect, it } from 'vitest'

import { captureAnchorInfo, findElementByAnchor } from '../content/anchorLocator'
import { extractStableAttrs, isDynamicToken, pickBestClass, scoreAttribute } from '../content/selectorScoring'

describe('content/selectorScoring', () => {
  it('filters dynamic framework hashes, UUIDs, React useId, and ephemeral states', () => {
    expect(isDynamicToken('css-1a2b3c4')).toBe(true)
    expect(isDynamicToken('sc-bdVaJa')).toBe(true)
    expect(isDynamicToken('el-id-1024-56')).toBe(true)
    expect(isDynamicToken(':r0:')).toBe(true)
    expect(isDynamicToken('data-v-7ba5bd90')).toBe(true)
    expect(isDynamicToken('Button_root__a1B2c')).toBe(true)
    expect(isDynamicToken('550e8400-e29b-41d4-a716-446655440000')).toBe(true)
    expect(isDynamicToken('active')).toBe(true)
    expect(isDynamicToken('ant-btn-hovered')).toBe(true)
    expect(isDynamicToken('row-1703123456789')).toBe(true)

    // Stable semantic tokens should pass
    expect(isDynamicToken('submit-btn')).toBe(false)
    expect(isDynamicToken('login-form')).toBe(false)
    expect(isDynamicToken('phone-input')).toBe(false)
    expect(isDynamicToken('user_profile_card')).toBe(false)
  })

  it('scores stable attributes in expected priority order', () => {
    expect(scoreAttribute('data-testid', 'login-submit')).toBeGreaterThan(scoreAttribute('aria-label', '登录'))
    expect(scoreAttribute('aria-label', '登录')).toBeGreaterThan(scoreAttribute('placeholder', '请输入手机号'))
    expect(scoreAttribute('style', 'color:red')).toBe(0)
    expect(scoreAttribute('id', 'el-id-9999-1')).toBe(0)
    expect(scoreAttribute('id', 'login-form')).toBeGreaterThan(80)
  })

  it('picks best semantic class and ignores dynamic/utility classes', () => {
    const container = document.createElement('div')
    container.innerHTML = `
      <button class="css-1a2b3c p-4 active submit-order-btn">提交</button>
      <button class="css-9f8e7d p-4 cancel-order-btn">取消</button>
    `
    const submitBtn = container.children[0] as HTMLElement
    expect(pickBestClass(submitBtn)).toBe('submit-order-btn')
  })

  it('extracts ranked stable attributes', () => {
    const input = document.createElement('input')
    input.setAttribute('data-testid', 'phone-field')
    input.setAttribute('aria-label', '手机号')
    input.setAttribute('placeholder', '请输入手机号')
    input.setAttribute('style', 'width: 100px')
    const attrs = extractStableAttrs(input)
    expect(attrs[0].name).toBe('data-testid')
    expect(attrs.map(a => a.name)).toContain('aria-label')
    expect(attrs.map(a => a.name)).not.toContain('style')
  })
})

describe('content/anchorLocator', () => {
  it('captures and recovers input bound via <label for="id"> even after id changes', () => {
    document.body.innerHTML = `
      <form>
        <div class="form-row">
          <label for="old-id">手机号：</label>
          <input id="old-id" type="text" placeholder="请输入" />
        </div>
      </form>
    `
    const input = document.querySelector('input') as HTMLElement
    const anchor = captureAnchorInfo(input)
    expect(anchor).not.toBeNull()
    expect(anchor?.text).toBe('手机号')
    expect(anchor?.relation).toBe('label-for')

    // Simulate frontend deploy: id & class completely changed, label-for updated
    document.body.innerHTML = `
      <form>
        <div class="css-9x8y7z">
          <label for="new-random-id">手机号：</label>
          <input id="new-random-id" type="text" placeholder="请输入" />
        </div>
      </form>
    `
    const recovered = findElementByAnchor(anchor)
    expect(recovered?.length).toBe(1)
    expect(recovered?.[0].id).toBe('new-random-id')
  })

  it('captures and recovers unlabeled input via preceding sibling label', () => {
    document.body.innerHTML = `
      <div class="form-item">
        <span class="field-label">企业名称 *</span>
        <div class="field-box"><input type="text" /></div>
      </div>
    `
    const input = document.querySelector('input') as HTMLElement
    const anchor = captureAnchorInfo(input)
    expect(anchor?.text).toBe('企业名称')

    // Mutate classes
    document.body.innerHTML = `
      <div class="css-abc123">
        <span class="css-def456">企业名称：</span>
        <div class="css-ghi789"><input type="text" data-recovered="yes" /></div>
      </div>
    `
    const recovered = findElementByAnchor(anchor)
    expect(recovered?.length).toBe(1)
    expect(recovered?.[0].getAttribute('data-recovered')).toBe('yes')
  })

  it('captures and recovers table cell via <th> column header', () => {
    document.body.innerHTML = `
      <table>
        <thead><tr><th>姓名</th><th>状态</th><th>操作</th></tr></thead>
        <tbody><tr><td>张三</td><td>已通过</td><td><button>审批</button></td></tr></tbody>
      </table>
    `
    const btn = document.querySelector('button') as HTMLElement
    const anchor = captureAnchorInfo(btn)
    expect(anchor?.relation).toBe('table-header')
    expect(anchor?.text).toBe('操作')

    const recovered = findElementByAnchor(anchor)
    expect(recovered?.length).toBe(1)
    expect(recovered?.[0]).toBe(btn)
  })
})
